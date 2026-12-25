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
import streamlit as st

from src import queries as q
from src import utils as u

st.set_page_config(
    page_title="Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG)",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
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


def _jalankan_kueri_inti(
    tickers: tuple[str, ...],
    clusters: tuple[str, ...],
    tgl_awal: date,
    tgl_akhir: date,
    granularitas: str,
    window_ma: int,
) -> dict:
    """Menjalankan kumpulan kueri DuckDB + transformasi Polars untuk satu kombinasi filter."""
    con = get_koneksi()
    ticker_arg = list(tickers) if tickers else None
    cluster_arg = list(clusters) if clusters else None

    panjang_hari = max(1, (tgl_akhir - tgl_awal).days)
    prev_akhir = tgl_awal - timedelta(days=1)
    prev_awal = prev_akhir - timedelta(days=panjang_hari)

    kpi = q.query_kpi(con, ticker_arg, tgl_awal, tgl_akhir, cluster_arg)
    kpi_lalu = q.query_kpi(con, ticker_arg, prev_awal, prev_akhir, cluster_arg)

    df_tren = q.query_tren_temporal(
        con, ticker_arg, tgl_awal, tgl_akhir, granularitas=granularitas, clusters=cluster_arg
    )
    df_tren = q.hitung_moving_average_polars(df_tren, col_name="rata_close", window_size=window_ma)

    df_sampel = q.query_sampel_data(
        con, ticker_arg, tgl_awal, tgl_akhir, clusters=cluster_arg, limit=1000
    )

    return {
        "kpi": kpi,
        "kpi_lalu": kpi_lalu,
        "tren": df_tren,
        "sampel": df_sampel,
    }


jalankan_kueri_cached = st.cache_data(ttl="1h", max_entries=64, show_spinner=False)(
    _jalankan_kueri_inti
)


def main() -> None:
    st.title("📈 Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG)")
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
        st.header("🔍 Filter Analisis")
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
            st.form_submit_button("Terapkan Filter", type="primary", width="stretch")

        st.divider()
        tanpa_cache = st.toggle(
            "Mode demo: matikan cache",
            value=False,
            help="Bandingkan kecepatan kueri dengan dan tanpa @st.cache_data.",
        )
        if st.button("Bersihkan cache data", width="stretch"):
            st.cache_data.clear()
            st.toast("Cache kueri berhasil dibersihkan.")

    # Validasi input rentang tanggal (date_input bisa mengembalikan 1 tanggal saat sedang diklik)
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

    granularitas = GRANULARITAS_MAP[label_gran]
    fungsi_kueri = _jalankan_kueri_inti if tanpa_cache else jalankan_kueri_cached

    t0 = time.perf_counter()
    with st.spinner("Menjalankan kueri analitik DuckDB..."):
        hasil = fungsi_kueri(
            tickers_aktif,
            tuple(sorted(cluster_terpilih)),
            tgl_awal,
            tgl_akhir,
            granularitas,
            window_ma,
        )
    durasi_ms = (time.perf_counter() - t0) * 1000.0

    kpi = hasil["kpi"]
    kpi_lalu = hasil["kpi_lalu"]

    # Penanganan hasil kosong yang aman tanpa error
    if not kpi["total_observasi"]:
        st.warning(
            "Tidak ditemukan data perdagangan untuk kombinasi filter yang dipilih. "
            "Coba perluas rentang tanggal atau ubah pilihan emiten dan klaster."
        )
        st.stop()

    label_emiten = ", ".join(tickers_aktif[:6]) + ("..." if len(tickers_aktif) > 6 else "")
    st.caption(
        f"Periode: **{tgl_awal:%d %b %Y} s.d. {tgl_akhir:%d %b %Y}** | "
        f"Emiten: **{label_emiten or 'Semua Emiten'}** | "
        f"Klaster: **{', '.join(cluster_terpilih) or 'Semua Klaster'}**"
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

    # --- Tab Layout ---
    tab_tren, tab_data = st.tabs(
        ["📈 Tren Temporal & Volume", "📋 Tabel Data & Ekspor"]
    )

    with tab_tren:
        st.subheader(f"Tren Harga Penutupan dan Moving Average ({label_gran})")
        df_tren = hasil["tren"]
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
        fig_tren.update_layout(
            title=f"Pergerakan Rata-rata Harga Penutupan ({label_gran})",
            xaxis_title="Periode Waktu",
            yaxis_title="Harga Penutupan Rata-rata (IDR)",
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(19,28,46,0.55)",
            hovermode="x unified",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            xaxis=dict(
                gridcolor="rgba(148,163,184,0.14)",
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
            yaxis=dict(gridcolor="rgba(148,163,184,0.14)"),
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
            f"Garis Moving Average ({window_ma} periode) membantu meredam fluktuasi jangka pendek "
            "sehingga arah tren utama dan pemulihan pasca gejolak pasar lebih mudah dibaca."
        )

        st.subheader(f"Total Volume Perdagangan ({label_gran})")
        fig_vol = px.bar(
            df_tren_pd,
            x="periode",
            y="total_volume",
            title=f"Akumulasi Volume Perdagangan per Periode ({label_gran})",
            labels={"periode": "Periode Waktu", "total_volume": "Total Volume (Lembar Saham)"},
            color_discrete_sequence=["#2dd4bf"],
            template="plotly_dark",
        )
        fig_vol.update_layout(
            hovermode="x unified",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(19,28,46,0.55)",
            xaxis=dict(gridcolor="rgba(148,163,184,0.14)"),
            yaxis=dict(gridcolor="rgba(148,163,184,0.14)"),
        )
        st.plotly_chart(fig_vol, width="stretch")

        puncak_vol = df_tren.sort("total_volume", descending=True).row(0, named=True)
        st.info(
            f"**Insight 2 (Aktivitas Likuiditas Pasar):** Total volume perdagangan pada filter "
            f"aktif mencapai **{u.format_angka_ringkas(kpi['total_volume'])} lembar** "
            f"(estimasi nilai **{u.format_rupiah_ringkas(kpi['total_nilai_transaksi'])}**). "
            f"Lonjakan aktivitas tertinggi terjadi pada periode **{puncak_vol['periode']}** "
            f"dengan volume **{u.format_angka_ringkas(puncak_vol['total_volume'])} lembar**, "
            f"dan tercatat **{kpi['jumlah_outlier']:,}** hari dengan anomali return ekstrem (IQR)."
        )

    with tab_data:
        st.subheader("Cuplikan Data Perdagangan Terfilter (Maksimal 1.000 Baris)")
        st.caption(
            "Menampilkan hingga 1.000 catatan terbaru dengan nilai transaksi terbesar "
            "(hasil klausa `LIMIT` di DuckDB, bukan memuat seluruh 2,46 juta baris ke memori)."
        )
        df_sampel = hasil["sampel"]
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

        col_dl1, col_dl2 = st.columns(2)
        with col_dl1:
            st.download_button(
                "⬇️ Unduh Ringkasan Tren (CSV)",
                data=df_tren.write_csv(),
                file_name=f"ringkasan_tren_ihsg_{granularitas}.csv",
                mime="text/csv",
                width="stretch",
            )
        with col_dl2:
            st.download_button(
                "⬇️ Unduh Cuplikan Data Terfilter (CSV)",
                data=df_sampel.write_csv(),
                file_name="sampel_saham_terfilter.csv",
                mime="text/csv",
                width="stretch",
            )

    st.divider()
    st.caption(
        f"⏱️ Waktu ambil data: **{durasi_ms:,.0f} ms** "
        f"({'tanpa cache' if tanpa_cache else 'dengan @st.cache_data & @st.cache_resource'}) | "
        "Disclaimer: Dashboard ini bersifat edukatif dan eksploratif berbasis data historis 2001-2023, "
        "bukan rekomendasi jual atau beli saham."
    )


if __name__ == "__main__":
    main()
