"""Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG 2001-2023).

Produk Data Interaktif untuk Tugas 2 Mata Kuliah Analisis Big Data.
Semua filter berparameter dan agregasi dikerjakan oleh DuckDB di `src/queries.py`
langsung di atas Parquet pada HuggingFace Datasets (hf://) atau folder lokal.
"""

from __future__ import annotations

import os
import time
from datetime import date, timedelta

import plotly.express as px
import plotly.graph_objects as go
import polars as pl
import streamlit as st

from src import queries as q
from src import utils as u

st.set_page_config(
    page_title="Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG)",
    page_icon=":material/candlestick_chart:",
    layout="wide",
    initial_sidebar_state="expanded",
)

MINIMAL_SVGS = {
    "candlestick": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="26" height="26" viewBox="0 0 24 24" '
        'fill="none" stroke="#10b981" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="6" y1="4" x2="6" y2="20"/><rect x="4" y="8" width="4" height="7" rx="1" fill="#10b981" fill-opacity="0.22"/>'
        '<line x1="12" y1="3" x2="12" y2="19"/><rect x="10" y="6" width="4" height="8" rx="1" fill="#f59e0b" stroke="#f59e0b" fill-opacity="0.22"/>'
        '<line x1="18" y1="5" x2="18" y2="21"/><rect x="16" y="10" width="4" height="6" rx="1" fill="#10b981" fill-opacity="0.22"/>'
        "</svg>"
    ),
    "sliders": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" '
        'fill="none" stroke="#10b981" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="4" y1="6" x2="20" y2="6"/><circle cx="9" cy="6" r="2" fill="#0b1220"/>'
        '<line x1="4" y1="12" x2="20" y2="12"/><circle cx="15" cy="12" r="2" fill="#0b1220"/>'
        '<line x1="4" y1="18" x2="20" y2="18"/><circle cx="11" cy="18" r="2" fill="#0b1220"/>'
        "</svg>"
    ),
}


def _judul_dengan_ikon(nama_ikon: str, teks: str, level: int = 1) -> None:
    """Merender judul dengan ikon SVG minimalis buatan sendiri tanpa emoticon."""
    svg = MINIMAL_SVGS.get(nama_ikon, "")
    ukuran = "1.95rem" if level == 1 else "1.15rem"
    margin = "0 0 0.2rem 0" if level == 1 else "0.2rem 0 0.6rem 0"
    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:10px;margin:{margin};">
            <span style="display:inline-flex;align-items:center;flex-shrink:0;">{svg}</span>
            <span style="font-size:{ukuran};font-weight:700;color:#e2e8f0;letter-spacing:-0.01em;line-height:1.2;">{teks}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

GRANULARITAS_MAP = {
    "Harian": "day",
    "Mingguan": "week",
    "Bulanan": "month",
}

PRESET_EMITEN = [
    "Top 5 Bluechip",
    "Top 10 Terlikuid",
    "Semua Emiten",
    "Pilih Manual",
]

WARNA_KLASTER = {
    "Stabil / Risiko Rendah": "#10b981",
    "Moderat / Likuid": "#38bdf8",
    "Dinamis / Risiko Menengah": "#f59e0b",
    "Volatil / Risiko Tinggi": "#f43f5e",
}

GRID_COLOR = "rgba(148,163,184,0.14)"
PLOT_BG = "rgba(19,28,46,0.55)"


def _gaya_gelap_plotly(fig: go.Figure, **extra_layout) -> go.Figure:
    """Menerapkan gaya konsisten Dark Trading Desk ke seluruh grafik Plotly."""
    layout = dict(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor=PLOT_BG,
        font=dict(color="#e2e8f0"),
        xaxis=dict(gridcolor=GRID_COLOR),
        yaxis=dict(gridcolor=GRID_COLOR),
    )
    layout.update(extra_layout)
    fig.update_layout(**layout)
    return fig


def _ambil_konfigurasi_sumber() -> tuple[str | None, str | None]:
    """Mengambil HF_DATASET dan HF_TOKEN dari Streamlit Secrets atau environment variable."""
    hf_dataset: str | None = None
    hf_token: str | None = None
    try:
        if "HF_DATASET" in st.secrets:
            hf_dataset = str(st.secrets["HF_DATASET"]).strip()
        if "HF_TOKEN" in st.secrets:
            hf_token = str(st.secrets["HF_TOKEN"]).strip()
    except Exception:
        pass

    if os.environ.get("USE_LOCAL_DATA", "").strip() == "1":
        return "", None
    return hf_dataset, hf_token


@st.cache_resource(ttl="6h", show_spinner="Menghubungkan DuckDB ke dataset Parquet...")
def get_koneksi():
    """Membuat koneksi DuckDB sekali per proses server untuk dipakai bersama antar sesi."""
    hf_dataset, hf_token = _ambil_konfigurasi_sumber()
    return q.buat_koneksi(hf_dataset=hf_dataset, hf_token=hf_token)


@st.cache_data(ttl="6h", show_spinner=False)
def ambil_opsi_filter() -> dict:
    """Mengambil daftar emiten, klaster risiko, dan rentang tanggal dari DuckDB."""
    con = get_koneksi()
    opsi = q.query_opsi_filter(con)
    top10 = q.query_top_likuid(con, n=10)["ticker"].to_list()
    opsi["top10_likuid"] = top10
    return opsi


def _kueri_tren(
    tickers: tuple[str, ...],
    clusters: tuple[str, ...],
    tgl_awal: date,
    tgl_akhir: date,
    granularitas: str,
    window_ma: int,
) -> pl.DataFrame:
    con = get_koneksi()
    df_tren = q.query_tren_temporal(
        con,
        list(tickers) if tickers else None,
        tgl_awal,
        tgl_akhir,
        granularitas=granularitas,
        clusters=list(clusters) if clusters else None,
    )
    return q.hitung_moving_average_polars(df_tren, col_name="rata_close", window_size=window_ma)


def _kueri_analitik_harian(
    tickers: tuple[str, ...],
    clusters: tuple[str, ...],
    tgl_awal: date,
    tgl_akhir: date,
) -> dict:
    """Kueri analitik harian yang tidak bergantung pada granularitas maupun window MA."""
    con = get_koneksi()
    ticker_arg = list(tickers) if tickers else None
    cluster_arg = list(clusters) if clusters else None

    panjang_hari = max(1, (tgl_akhir - tgl_awal).days)
    prev_akhir = tgl_awal - timedelta(days=1)
    prev_awal = prev_akhir - timedelta(days=panjang_hari)

    return {
        "kpi": q.query_kpi(con, ticker_arg, tgl_awal, tgl_akhir, cluster_arg),
        "kpi_lalu": q.query_kpi(con, ticker_arg, prev_awal, prev_akhir, cluster_arg),
        "top_likuid": q.query_top_likuid(con, ticker_arg, tgl_awal, tgl_akhir, n=15, clusters=cluster_arg),
        "distribusi": q.query_distribusi_emiten(
            con, ticker_arg, tgl_awal, tgl_akhir, clusters=cluster_arg, max_rows=15_000
        ),
        "siklus_hari": q.query_siklus_hari(con, ticker_arg, tgl_awal, tgl_akhir, clusters=cluster_arg),
        "korelasi": q.query_korelasi_ohlcv(con, ticker_arg, tgl_awal, tgl_akhir, clusters=cluster_arg),
        "sampel": q.query_sampel_data(
            con, ticker_arg, tgl_awal, tgl_akhir, clusters=cluster_arg, limit=1000
        ),
    }


def _kueri_model_dan_profil(
    tickers: tuple[str, ...],
    clusters: tuple[str, ...],
) -> dict:
    """Membaca tabel ringkas profil klaster emiten dan evaluasi model dari memori DuckDB."""
    con = get_koneksi()
    ticker_arg = list(tickers) if tickers else None
    cluster_arg = list(clusters) if clusters else None
    return {
        "profil": q.query_profil_emiten(con, tickers=ticker_arg, clusters=cluster_arg, limit=250),
        "evaluasi_model": q.query_evaluasi_model(con, tickers=ticker_arg),
        "metrik_model": q.query_metrik_model(con),
        "feature_importance": q.query_feature_importance(con),
    }


kueri_tren_cached = st.cache_data(ttl="1h", max_entries=64, show_spinner=False)(_kueri_tren)
kueri_analitik_cached = st.cache_data(ttl="1h", max_entries=64, show_spinner=False)(
    _kueri_analitik_harian
)
kueri_model_cached = st.cache_data(ttl="1h", max_entries=64, show_spinner=False)(
    _kueri_model_dan_profil
)


def main() -> None:
    _judul_dengan_ikon("candlestick", "Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG)", level=1)
    st.caption(
        "Produk Data Interaktif Tugas 2 Analisis Big Data | "
        "Dataset 824 emiten BEI (2,46 juta baris, 2001-2023) dengan backend DuckDB + Polars"
    )

    try:
        opsi = ambil_opsi_filter()
    except Exception as exc:
        st.error(f"Gagal terhubung ke sumber data Parquet: {exc}")
        st.info(
            "Pastikan dataset publik HuggingFace Datasets dapat diakses atau "
            "jalankan `python src/pipeline.py` terlebih dahulu untuk mode lokal."
        )
        st.stop()

    daftar_ticker = opsi["tickers"]
    daftar_cluster = opsi["clusters"]
    tgl_min = opsi["tgl_min"]
    tgl_max = opsi["tgl_max"]
    default_awal = max(tgl_min, date(2018, 1, 1))
    bluechip_tersedia = [t for t in q.BLUECHIP_DEFAULT if t in daftar_ticker]

    # --- Sidebar Filters ---
    with st.sidebar:
        _judul_dengan_ikon("sliders", "Filter Analisis", level=2)
        with st.form("form_filter"):
            preset = st.selectbox(
                "Preset Emiten",
                options=PRESET_EMITEN,
                index=0,
                help="Pilih kelompok saham cepat atau pilih manual di bawah.",
            )
            ticker_manual = st.multiselect(
                "Kode Saham (untuk Pilih Manual)",
                options=daftar_ticker,
                default=bluechip_tersedia,
                placeholder="Pilih satu atau lebih emiten",
            )
            cluster_terpilih = st.multiselect(
                "Klaster Profil Risiko (K-Means)",
                options=daftar_cluster,
                default=[],
                placeholder="Semua klaster",
            )
            rentang_tgl = st.date_input(
                "Rentang Tanggal Perdagangan",
                value=(default_awal, tgl_max),
                min_value=tgl_min,
                max_value=tgl_max,
            )
            label_gran = st.radio(
                "Granularitas Tren",
                options=list(GRANULARITAS_MAP.keys()),
                index=2,
                horizontal=True,
            )
            window_ma = st.slider(
                "Jendela Moving Average (periode)",
                min_value=3,
                max_value=30,
                value=7,
            )
            st.form_submit_button(
                "Terapkan Filter",
                type="primary",
                icon=":material/filter_alt:",
                width="stretch",
            )

        st.divider()
        tanpa_cache = st.toggle(
            "Mode demo: matikan cache",
            value=False,
            help="Bandingkan kecepatan kueri dengan dan tanpa @st.cache_data.",
        )
        if st.button("Bersihkan cache data", icon=":material/refresh:", width="stretch"):
            st.cache_data.clear()
            st.toast("Cache kueri berhasil dibersihkan.")

    # Validasi input rentang tanggal
    if not isinstance(rentang_tgl, (tuple, list)) or len(rentang_tgl) != 2:
        st.info("Pilih tanggal awal dan tanggal akhir di sidebar, lalu klik **Terapkan Filter**.")
        st.stop()
    tgl_awal, tgl_akhir = rentang_tgl
    if tgl_awal > tgl_akhir:
        st.warning("Tanggal awal tidak boleh lebih besar daripada tanggal akhir.")
        st.stop()

    # Tentukan daftar emiten aktif berdasarkan preset
    if preset == "Top 5 Bluechip":
        tickers_aktif = tuple(bluechip_tersedia)
    elif preset == "Top 10 Terlikuid":
        tickers_aktif = tuple(opsi["top10_likuid"])
    elif preset == "Semua Emiten":
        tickers_aktif = ()
    else:
        tickers_aktif = tuple(sorted(ticker_manual))
        if not tickers_aktif and not cluster_terpilih:
            st.warning(
                "Pada mode **Pilih Manual**, pilih minimal satu kode saham atau satu klaster risiko."
            )
            st.stop()

    clusters_aktif = tuple(sorted(cluster_terpilih))
    granularitas = GRANULARITAS_MAP[label_gran]

    fn_tren = _kueri_tren if tanpa_cache else kueri_tren_cached
    fn_analitik = _kueri_analitik_harian if tanpa_cache else kueri_analitik_cached
    fn_model = _kueri_model_dan_profil if tanpa_cache else kueri_model_cached

    t0 = time.perf_counter()
    with st.spinner("Menjalankan kueri analitik DuckDB..."):
        df_tren = fn_tren(tickers_aktif, clusters_aktif, tgl_awal, tgl_akhir, granularitas, window_ma)
        analitik = fn_analitik(tickers_aktif, clusters_aktif, tgl_awal, tgl_akhir)
        model_data = fn_model(tickers_aktif, clusters_aktif)
    durasi_ms = (time.perf_counter() - t0) * 1000.0

    kpi = analitik["kpi"]
    kpi_lalu = analitik["kpi_lalu"]

    # Penanganan hasil kosong yang aman tanpa error
    if not kpi["total_observasi"] or df_tren.is_empty():
        st.warning(
            "Tidak ditemukan data perdagangan untuk kombinasi filter yang dipilih. "
            "Coba perluas rentang tanggal atau ubah pilihan emiten dan klaster."
        )
        st.stop()

    label_emiten = ", ".join(tickers_aktif[:6]) + ("..." if len(tickers_aktif) > 6 else "")
    st.caption(
        f"Periode: **{tgl_awal:%d %b %Y} s.d. {tgl_akhir:%d %b %Y}** | "
        f"Emiten: **{label_emiten or 'Semua Emiten'}** | "
        f"Klaster: **{', '.join(clusters_aktif) or 'Semua Klaster'}**"
    )

    # --- 4 Kartu KPI Utama ---
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Total Observasi",
        f"{kpi['total_observasi']:,}".replace(",", "."),
        u.hitung_delta_persen(kpi["total_observasi"], kpi_lalu["total_observasi"]),
        border=True,
    )
    c2.metric(
        "Emiten Aktif",
        f"{kpi['jumlah_emiten']:,}".replace(",", "."),
        help="Jumlah kode saham unik yang tercatat pada filter aktif.",
        border=True,
    )
    c3.metric(
        "Rata-rata Harga Penutupan",
        u.format_rupiah(kpi["rata_close"]),
        u.hitung_delta_persen(kpi["rata_close"], kpi_lalu["rata_close"]),
        border=True,
    )
    c4.metric(
        "Total Volume Perdagangan",
        f"{u.format_angka_ringkas(kpi['total_volume'])} lembar",
        u.hitung_delta_persen(kpi["total_volume"], kpi_lalu["total_volume"]),
        border=True,
    )

    # --- 4 Tab Analitik Utama ---
    tab_tren, tab_risiko, tab_likuid_ml, tab_data = st.tabs(
        [
            ":material/show_chart: Tren Temporal & Volume",
            ":material/bubble_chart: Risiko, Distribusi & Clustering",
            ":material/analytics: Likuiditas, Siklus & Model ML",
            ":material/table_view: Tabel Data & Ekspor",
        ]
    )

    # =========================================================================
    # TAB 1: Tren Temporal & Volume (Grafik 1 & Grafik 2 + Insight 1 & 2)
    # =========================================================================
    with tab_tren:
        st.subheader(f"Tren Harga Penutupan dan Moving Average ({label_gran})")
        kolom_ma = f"ma_{window_ma}"
        df_tren_pd = df_tren.to_pandas()

        fig_tren = go.Figure()
        fig_tren.add_trace(
            go.Scatter(
                x=df_tren_pd["periode"],
                y=df_tren_pd["rata_close"],
                mode="lines",
                name="Rata-rata Harga Penutupan",
                line=dict(color="#10b981", width=1.8),
                fill="tozeroy",
                fillcolor="rgba(16, 185, 129, 0.10)",
            )
        )
        fig_tren.add_trace(
            go.Scatter(
                x=df_tren_pd["periode"],
                y=df_tren_pd[kolom_ma],
                mode="lines",
                name=f"Moving Average ({window_ma} periode)",
                line=dict(color="#f59e0b", width=2.8),
            )
        )
        _gaya_gelap_plotly(
            fig_tren,
            title=f"Pergerakan Rata-rata Harga Penutupan ({label_gran})",
            xaxis_title="Periode Waktu",
            yaxis_title="Harga Penutupan Rata-rata (IDR)",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            xaxis=dict(
                gridcolor=GRID_COLOR,
                rangeslider=dict(visible=True, bgcolor="rgba(19,28,46,0.8)"),
                rangeselector=dict(
                    bgcolor="#131c2e",
                    activecolor="#10b981",
                    buttons=[
                        dict(count=1, label="1T", step="year", stepmode="backward"),
                        dict(count=3, label="3T", step="year", stepmode="backward"),
                        dict(count=5, label="5T", step="year", stepmode="backward"),
                        dict(step="all", label="Semua"),
                    ],
                ),
            ),
        )
        st.plotly_chart(fig_tren, width="stretch")

        harga_awal = df_tren["rata_close"][0]
        harga_akhir = df_tren["rata_close"][-1]
        perubahan_periode = (
            ((harga_akhir - harga_awal) / harga_awal * 100.0) if harga_awal else 0.0
        )
        st.info(
            f"**Insight 1 (Tren Harga & Momentum):** Pada periode {tgl_awal:%b %Y} sampai "
            f"{tgl_akhir:%b %Y}, rata-rata harga penutupan bergerak dari "
            f"**{u.format_rupiah(harga_awal)}** menjadi **{u.format_rupiah(harga_akhir)}** "
            f"({u.format_persen(perubahan_periode, show_sign=True)}), dengan rata-rata "
            f"return harian sebesar **{u.format_persen(kpi['rata_return_pct'], show_sign=True)}**. "
            f"Kurva Moving Average ({window_ma} periode) membantu menyaring fluktuasi singkat "
            "agar arah tren jangka panjang dan pemulihan pasca gejolak pasar lebih jelas."
        )

        st.subheader(f"Total Volume Perdagangan ({label_gran})")
        fig_vol = px.bar(
            df_tren_pd,
            x="periode",
            y="total_volume",
            title=f"Akumulasi Volume Perdagangan per Periode ({label_gran})",
            labels={"periode": "Periode Waktu", "total_volume": "Total Volume (Lembar Saham)"},
            color_discrete_sequence=["#2dd4bf"],
        )
        _gaya_gelap_plotly(fig_vol, hovermode="x unified")
        st.plotly_chart(fig_vol, width="stretch")

        puncak_vol = df_tren.sort("total_volume", descending=True).row(0, named=True)
        st.info(
            f"**Insight 2 (Aktivitas Likuiditas Pasar):** Total volume perdagangan pada filter "
            f"aktif mencapai **{u.format_angka_ringkas(kpi['total_volume'])} lembar** "
            f"(estimasi nilai **{u.format_rupiah_ringkas(kpi['total_nilai_transaksi'])}**). "
            f"Lonjakan aktivitas tertinggi terjadi pada periode **{puncak_vol['periode']}** "
            f"dengan volume **{u.format_angka_ringkas(puncak_vol['total_volume'])} lembar**, "
            f"serta tercatat **{kpi['jumlah_outlier']:,}** hari dengan anomali return ekstrem (IQR)."
        )

    # =========================================================================
    # TAB 2: Risiko, Distribusi & Clustering K-Means (Grafik 3 & 4 + Insight 3)
    # =========================================================================
    with tab_risiko:
        st.subheader("Pemetaan Risiko vs Return & Segmentasi K-Means Clustering")
        df_profil = model_data["profil"]
        df_metrik = model_data["metrik_model"]

        if not df_profil.is_empty():
            df_profil_plot = df_profil.filter(pl.col("total_volume_miliar") > 0)
            fig_scatter = px.scatter(
                df_profil_plot.to_pandas(),
                x="volatilitas_std",
                y="avg_daily_return",
                size="total_volume_miliar",
                color="cluster_label",
                color_discrete_map=WARNA_KLASTER,
                hover_name="ticker",
                hover_data={
                    "avg_close": ":.0f",
                    "hari_aktif": True,
                    "jumlah_outlier": True,
                    "total_volume_miliar": ":.2f",
                    "volatilitas_std": ":.3f",
                    "avg_daily_return": ":.3f",
                },
                title="Profil Risiko (Volatilitas) vs Rata-rata Return Harian per Klaster Emiten",
                labels={
                    "volatilitas_std": "Risiko / Volatilitas (Std Dev Return Harian %)",
                    "avg_daily_return": "Rata-rata Return Harian (%)",
                    "total_volume_miliar": "Total Volume (Miliar Lembar)",
                    "cluster_label": "Klaster K-Means",
                },
                size_max=42,
            )
            _gaya_gelap_plotly(
                fig_scatter,
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            st.plotly_chart(fig_scatter, width="stretch")

            ringkas_klaster = (
                df_profil.group_by("cluster_label")
                .agg(
                    pl.len().alias("jumlah_emiten"),
                    pl.col("volatilitas_std").mean().round(2).alias("rata_vol"),
                    pl.col("avg_daily_return").mean().round(3).alias("rata_ret"),
                )
                .sort("rata_vol")
            )
            klaster_dominan = ringkas_klaster.sort("jumlah_emiten", descending=True).row(0, named=True)
            sil_rows = (
                df_metrik.filter(pl.col("silhouette_score").is_not_null())
                if not df_metrik.is_empty()
                else pl.DataFrame()
            )
            sil_teks = (
                f"{sil_rows['silhouette_score'][0]:.4f}" if not sil_rows.is_empty() else "-"
            )
            st.info(
                f"**Insight 3 (Segmentasi Profil Risiko-Return K-Means):** Dari "
                f"**{df_profil.height} emiten** yang ditampilkan (evaluasi K-Means k=4 menghasilkan "
                f"Silhouette Score **{sil_teks}**), kelompok terbanyak adalah "
                f"**{klaster_dominan['cluster_label']}** sebanyak "
                f"**{klaster_dominan['jumlah_emiten']} emiten** dengan rata-rata volatilitas "
                f"**{klaster_dominan['rata_vol']}%** dan rata-rata return harian "
                f"**{u.format_persen(klaster_dominan['rata_ret'], show_sign=True)}**. "
                "Saham dengan volatilitas rendah cenderung memberikan pergerakan lebih stabil, "
                "sedangkan saham di kanan grafik menawarkan fluktuasi tinggi beserta risiko besar."
            )
        else:
            st.warning("Data profil klaster emiten tidak tersedia untuk filter ini.")

        st.divider()
        st.subheader("Distribusi Harga / Return Harian & Deteksi Anomali (IQR)")
        df_dist = analitik["distribusi"]
        if not df_dist.is_empty():
            metrik_box = st.radio(
                "Variabel distribusi yang ditampilkan:",
                options=["daily_return_pct", "close"],
                horizontal=True,
                format_func=lambda m: (
                    "Return Harian (%)" if m == "daily_return_pct" else "Harga Penutupan (IDR)"
                ),
            )
            top_emiten_box = (
                df_dist.group_by("ticker")
                .len()
                .sort("len", descending=True)
                .head(10)["ticker"]
                .to_list()
            )
            df_box = df_dist.filter(
                pl.col("ticker").is_in(top_emiten_box) & pl.col(metrik_box).is_not_null()
            )
            label_y = "Return Harian (%)" if metrik_box == "daily_return_pct" else "Harga Penutupan (IDR)"
            fig_box = px.box(
                df_box.to_pandas(),
                x="ticker",
                y=metrik_box,
                color="ticker",
                points="outliers",
                title=f"Distribusi {label_y} dan Pencilan (Maksimal 10 Emiten Teraktif di Filter)",
                labels={"ticker": "Kode Emiten", metrik_box: label_y},
            )
            _gaya_gelap_plotly(fig_box, showlegend=False)
            st.plotly_chart(fig_box, width="stretch")

            persen_out = (kpi["jumlah_outlier"] / kpi["total_observasi"] * 100.0) if kpi["total_observasi"] else 0.0
            st.caption(
                f"Proporsi hari perdagangan dengan anomali return IQR pada filter aktif: "
                f"**{persen_out:.2f}%** ({kpi['jumlah_outlier']:,} dari {kpi['total_observasi']:,} observasi)."
            )
        else:
            st.warning("Tidak ada data distribusi untuk filter aktif.")

    # =========================================================================
    # TAB 3: Likuiditas, Siklus Pasar, Korelasi & Evaluasi Model ML (Grafik 5-9)
    # =========================================================================
    with tab_likuid_ml:
        col_kiri, col_kanan = st.columns(2)

        with col_kiri:
            st.subheader("Top Emiten Paling Likuid")
            df_top = analitik["top_likuid"]
            if not df_top.is_empty():
                fig_top = px.bar(
                    df_top.sort("total_volume_miliar").to_pandas(),
                    x="total_volume_miliar",
                    y="ticker",
                    orientation="h",
                    color="total_volume_miliar",
                    color_continuous_scale="Tealgrn",
                    title="Top 15 Emiten Berdasarkan Total Volume Perdagangan",
                    labels={
                        "total_volume_miliar": "Total Volume (Miliar Lembar)",
                        "ticker": "Kode Emiten",
                    },
                )
                _gaya_gelap_plotly(fig_top, coloraxis_showscale=False)
                st.plotly_chart(fig_top, width="stretch")

        with col_kanan:
            st.subheader("Siklus Return per Hari Perdagangan")
            df_siklus = analitik["siklus_hari"]
            if not df_siklus.is_empty():
                fig_siklus = px.bar(
                    df_siklus.to_pandas(),
                    x="hari",
                    y="avg_return_pct",
                    color="avg_return_pct",
                    color_continuous_scale="RdYlGn",
                    title="Rata-rata Return Harian Berdasarkan Hari (Senin-Jumat)",
                    labels={
                        "hari": "Hari Perdagangan",
                        "avg_return_pct": "Rata-rata Return Harian (%)",
                    },
                )
                _gaya_gelap_plotly(fig_siklus, coloraxis_showscale=False)
                st.plotly_chart(fig_siklus, width="stretch")

        st.subheader("Matriks Korelasi Variabel Harga dan Volume (OHLCV)")
        df_corr = analitik["korelasi"]
        if not df_corr.is_empty():
            variabel = df_corr["variabel"].to_list()
            matriks = df_corr.drop("variabel").to_numpy()
            fig_corr = px.imshow(
                matriks,
                x=variabel,
                y=variabel,
                text_auto=".2f",
                zmin=-1.0,
                zmax=1.0,
                color_continuous_scale="Teal",
                title="Heatmap Korelasi OHLCV (Dihitung Langsung oleh DuckDB)",
                labels={"x": "Variabel", "y": "Variabel", "color": "Korelasi"},
            )
            _gaya_gelap_plotly(fig_corr)
            st.plotly_chart(fig_corr, width="stretch")

        # Insight 4: Likuiditas, Siklus Hari & Korelasi
        if not df_top.is_empty() and not df_siklus.is_empty():
            top1 = df_top.row(0, named=True)
            hari_tertinggi = df_siklus.sort("avg_return_pct", descending=True).row(0, named=True)
            hari_terendah = df_siklus.sort("avg_return_pct", descending=False).row(0, named=True)
            st.info(
                f"**Insight 4 (Likuiditas, Siklus Mingguan & Korelasi):** Pada filter aktif, "
                f"**{top1['ticker']}** memimpin volume perdagangan sebesar "
                f"**{top1['total_volume_miliar']:,.2f} miliar lembar** "
                f"(estimasi nilai **{top1['total_nilai_triliun']:,.2f} triliun IDR**). "
                f"Secara musiman mingguan, rata-rata return tertinggi tercatat pada hari "
                f"**{hari_tertinggi['hari']} ({u.format_persen(hari_tertinggi['avg_return_pct'], show_sign=True)})** "
                f"sedangkan terendah pada hari **{hari_terendah['hari']} "
                f"({u.format_persen(hari_terendah['avg_return_pct'], show_sign=True)})**. "
                "Sementara itu, keempat variabel harga (open, high, low, close) berkorelasi sangat kuat "
                "(mendekati 1,00), tetapi hampir tidak berkorelasi dengan volume transaksi."
            )

        st.divider()
        st.subheader("Evaluasi Model Prediksi Volatilitas 5 Hari (Split Temporal 2001-2020 vs 2021-2023)")

        df_metrik = model_data["metrik_model"]
        df_eval = model_data["evaluasi_model"]
        df_imp = model_data["feature_importance"]

        if not df_metrik.is_empty():
            hgb_row = df_metrik.filter(pl.col("model_name") == "HistGradientBoostingRegressor")
            ridge_row = df_metrik.filter(pl.col("model_name").str.contains("Ridge"))

            if not hgb_row.is_empty() and not ridge_row.is_empty():
                hgb = hgb_row.row(0, named=True)
                ridge = ridge_row.row(0, named=True)
                m1, m2, m3, m4 = st.columns(4)
                m1.metric(
                    "RMSE HistGradientBoosting",
                    f"{hgb['rmse']:.4f}",
                    f"{hgb['rmse'] - ridge['rmse']:+.4f} vs Ridge",
                    delta_color="inverse",
                    border=True,
                )
                m2.metric(
                    "MAE HistGradientBoosting",
                    f"{hgb['mae']:.4f}",
                    f"{hgb['mae'] - ridge['mae']:+.4f} vs Ridge",
                    delta_color="inverse",
                    border=True,
                )
                m3.metric(
                    "R2 Score (Uji 2021-2023)",
                    f"{hgb['r2']:.4f}",
                    f"{hgb['r2'] - ridge['r2']:+.4f} vs Ridge",
                    border=True,
                )
                m4.metric(
                    "Ukuran Data Uji",
                    f"{hgb['test_rows']:,} baris".replace(",", "."),
                    help="Data uji murni 2021-2023 tanpa kebocoran temporal.",
                    border=True,
                )

            col_m1, col_m2 = st.columns(2)
            with col_m1:
                if not df_eval.is_empty():
                    df_eval_pd = df_eval.to_pandas()
                    fig_eval = go.Figure()
                    fig_eval.add_trace(
                        go.Scatter(
                            x=df_eval_pd["periode_bulan"],
                            y=df_eval_pd["aktual_vol_5d"],
                            mode="lines+markers",
                            name="Volatilitas Aktual",
                            line=dict(color="#e2e8f0", width=2.2),
                        )
                    )
                    fig_eval.add_trace(
                        go.Scatter(
                            x=df_eval_pd["periode_bulan"],
                            y=df_eval_pd["prediksi_hgb"],
                            mode="lines",
                            name="Prediksi HistGradientBoosting",
                            line=dict(color="#10b981", width=2.4),
                        )
                    )
                    fig_eval.add_trace(
                        go.Scatter(
                            x=df_eval_pd["periode_bulan"],
                            y=df_eval_pd["prediksi_ridge"],
                            mode="lines",
                            name="Baseline Ridge",
                            line=dict(color="#f59e0b", width=1.8, dash="dot"),
                        )
                    )
                    _gaya_gelap_plotly(
                        fig_eval,
                        title="Aktual vs Prediksi Volatilitas 5 Hari (Periode Uji 2021-2023)",
                        xaxis_title="Bulan (Periode Uji)",
                        yaxis_title="Volatilitas Return 5 Hari (%)",
                        hovermode="x unified",
                        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                    )
                    st.plotly_chart(fig_eval, width="stretch")

            with col_m2:
                if not df_imp.is_empty():
                    df_imp_pd = df_imp.sort("importance_mean").to_pandas()
                    fig_imp = px.bar(
                        df_imp_pd,
                        x="importance_mean",
                        y="fitur",
                        orientation="h",
                        error_x="importance_std",
                        color="importance_mean",
                        color_continuous_scale="Emrld",
                        title="Permutation Feature Importance (Model HistGradientBoosting)",
                        labels={
                            "importance_mean": "Kenaikan RMSE Jika Fitur Diacak",
                            "fitur": "Fitur Prediktor",
                        },
                    )
                    _gaya_gelap_plotly(fig_imp, coloraxis_showscale=False)
                    st.plotly_chart(fig_imp, width="stretch")

            if not hgb_row.is_empty() and not ridge_row.is_empty() and not df_imp.is_empty():
                hgb = hgb_row.row(0, named=True)
                ridge = ridge_row.row(0, named=True)
                top_fitur = df_imp.row(0, named=True)
                kedua_fitur = df_imp.row(1, named=True) if df_imp.height > 1 else top_fitur
                st.info(
                    f"**Insight 5 (Evaluasi Model Prediksi Volatilitas):** Pada **{hgb['test_rows']:,} "
                    f"baris uji (2021-2023)**, model `HistGradientBoostingRegressor` mencatat "
                    f"**RMSE {hgb['rmse']:.4f}**, **MAE {hgb['mae']:.4f}**, dan **$R^2$ {hgb['r2']:.4f}**, "
                    f"mengungguli baseline `Ridge Regression` (RMSE {ridge['rmse']:.4f}, $R^2$ {ridge['r2']:.4f}). "
                    f"Fitur paling dominan adalah **`{top_fitur['fitur']}`** "
                    f"(importance `{top_fitur['importance_mean']:.4f}`) diikuti "
                    f"**`{kedua_fitur['fitur']}`** (`{kedua_fitur['importance_mean']:.4f}`), "
                    "menunjukkan fenomena *volatility clustering*: saham yang bergejolak selama 20 hari terakhir "
                    "cenderung tetap memiliki risiko tinggi pada 5 hari berikutnya."
                )

            with st.expander("Lihat tabel lengkap metrik evaluasi seluruh model"):
                st.dataframe(df_metrik.to_pandas(), hide_index=True, width="stretch")

            st.info(
                "**Insight 6 (Keterbatasan Analisis & Etika Data):** Nilai $R^2$ sebesar 0,2873 pada "
                "prediksi volatilitas jangka pendek menegaskan bahwa pergerakan saham sangat dipengaruhi "
                "faktor eksternal di luar data OHLCV (berita makro, suku bunga, dan aksi korporasi). "
                "Dataset ini murni berisi transaksi agregat publik per emiten tanpa data pribadi individu "
                "(aman terhadap UU PDP No. 27 Tahun 2022), dan seluruh hasil model ditujukan untuk "
                "eksplorasi akademik, bukan rekomendasi investasi."
            )
        else:
            st.warning("Tabel evaluasi model tidak tersedia.")

    # =========================================================================
    # TAB 4: Tabel Data Detail & Ekspor CSV
    # =========================================================================
    with tab_data:
        st.subheader("Cuplikan Data Perdagangan Terfilter (Maksimal 1.000 Baris)")
        st.caption(
            "Menampilkan hingga 1.000 catatan terbaru dengan nilai transaksi terbesar "
            "(hasil klausa `LIMIT` di DuckDB, bukan memuat seluruh 2,46 juta baris ke memori)."
        )
        df_sampel = analitik["sampel"]
        st.dataframe(
            df_sampel.to_pandas(),
            hide_index=True,
            height=420,
            width="stretch",
            column_config={
                "timestamp": st.column_config.DateColumn("Tanggal", format="DD MMM YYYY"),
                "ticker": st.column_config.TextColumn("Emiten"),
                "open": st.column_config.NumberColumn("Open (IDR)", format="%.0f"),
                "high": st.column_config.NumberColumn("High (IDR)", format="%.0f"),
                "low": st.column_config.NumberColumn("Low (IDR)", format="%.0f"),
                "close": st.column_config.NumberColumn("Close (IDR)", format="%.0f"),
                "volume": st.column_config.NumberColumn("Volume", format="%.0f"),
                "nilai_transaksi": st.column_config.NumberColumn("Nilai Transaksi (IDR)", format="%.0f"),
                "daily_return_pct": st.column_config.NumberColumn("Return Harian (%)", format="%.2f%%"),
                "is_outlier": st.column_config.CheckboxColumn("Outlier IQR"),
            },
        )

        col_dl1, col_dl2, col_dl3 = st.columns(3)
        with col_dl1:
            st.download_button(
                "Unduh Ringkasan Tren (CSV)",
                data=df_tren.write_csv(),
                file_name=f"ringkasan_tren_ihsg_{granularitas}.csv",
                mime="text/csv",
                icon=":material/download:",
                width="stretch",
            )
        with col_dl2:
            df_profil_dl = model_data["profil"]
            st.download_button(
                "Unduh Profil Klaster Emiten (CSV)",
                data=df_profil_dl.write_csv() if not df_profil_dl.is_empty() else "",
                file_name="profil_klaster_emiten_ihsg.csv",
                mime="text/csv",
                icon=":material/download:",
                disabled=df_profil_dl.is_empty(),
                width="stretch",
            )
        with col_dl3:
            st.download_button(
                "Unduh Cuplikan Data Terfilter (CSV)",
                data=df_sampel.write_csv(),
                file_name="sampel_saham_terfilter.csv",
                mime="text/csv",
                icon=":material/download:",
                width="stretch",
            )

    st.divider()
    st.caption(
        f":material/schedule: Waktu ambil data: **{durasi_ms:,.0f} ms** "
        f"({'tanpa cache' if tanpa_cache else 'dengan @st.cache_data & @st.cache_resource'}) | "
        "Disclaimer: Dashboard ini bersifat edukatif dan eksploratif berbasis data historis 2001-2023, "
        "bukan rekomendasi jual atau beli saham."
    )


if __name__ == "__main__":
    main()
