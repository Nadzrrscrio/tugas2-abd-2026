"""Modul kueri backend (DuckDB + Polars) untuk Dashboard Analitik Saham Indonesia (BEI / IHSG).

Seluruh filter berparameter (`?`) dan agregasi skala besar dikerjakan di DuckDB.
Modul ini tidak mengimpor Streamlit agar modular dan mudah diuji dengan pytest.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Sequence

import duckdb
import polars as pl

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"

# Dataset olahan publik di HuggingFace Datasets (dapat ditimpa lewat env/Secrets HF_DATASET).
DEFAULT_HF_DATASET = "Nadzrrscrio/ihsg-stock-processed"

NAMA_FILE_PARQUET = {
    "saham_harian": "ihsg_daily_clean.parquet",
    "agregat_bulanan": "ihsg_monthly_agg.parquet",
    "profil_emiten": "ihsg_emiten_profile.parquet",
    "evaluasi_model": "ihsg_model_eval.parquet",
    "metrik_model": "ihsg_model_metrics.parquet",
    "feature_importance": "ihsg_feature_importance.parquet",
}

NAMA_HARI_ID = {
    1: "Senin",
    2: "Selasa",
    3: "Rabu",
    4: "Kamis",
    5: "Jumat",
}

BLUECHIP_DEFAULT = ["BBCA", "BBRI", "BMRI", "TLKM", "ASII"]


def sumber_parquet(
    nama_tabel: str,
    hf_dataset: str | None = None,
    local_dir: Path = LOCAL_PROCESSED_DIR,
) -> str:
    """Menentukan path/URL Parquet (hf:// untuk HuggingFace Datasets, atau path lokal)."""
    if nama_tabel not in NAMA_FILE_PARQUET:
        raise ValueError(f"Nama tabel tidak dikenal: {nama_tabel}")

    filename = NAMA_FILE_PARQUET[nama_tabel]
    dataset_repo = (
        hf_dataset
        if hf_dataset is not None
        else os.environ.get("HF_DATASET", DEFAULT_HF_DATASET)
    ).strip()

    if dataset_repo:
        return f"hf://datasets/{dataset_repo}/{filename}"
    return (Path(local_dir) / filename).as_posix()


def buat_koneksi(
    hf_dataset: str | None = None,
    hf_token: str | None = None,
    local_dir: Path = LOCAL_PROCESSED_DIR,
) -> duckdb.DuckDBPyConnection:
    """Membuat koneksi DuckDB in-memory dengan VIEW harian dan TABLE ringkasan hemat memori.

    - `saham_harian` dibuat sebagai VIEW di atas Parquet agar 2,46 juta baris tidak disalin penuh ke RAM.
    - Tabel agregat/profil/model berukuran kecil disalin sekali ke memori agar filter cepat
      tanpa mengunduh ulang dari HuggingFace Datasets.
    """
    con = duckdb.connect()
    token = (hf_token or os.environ.get("HF_TOKEN", "")).strip()
    if token:
        con.execute("CREATE SECRET (TYPE huggingface, TOKEN ?)", [token])

    sumber_harian = sumber_parquet("saham_harian", hf_dataset=hf_dataset, local_dir=local_dir)
    con.execute(
        f"CREATE OR REPLACE VIEW saham_harian AS SELECT * FROM read_parquet('{sumber_harian}')"
    )

    tabel_ringkas = [
        "agregat_bulanan",
        "profil_emiten",
        "evaluasi_model",
        "metrik_model",
        "feature_importance",
    ]
    for nama in tabel_ringkas:
        sumber = sumber_parquet(nama, hf_dataset=hf_dataset, local_dir=local_dir)
        is_remote = sumber.startswith("hf://")
        if is_remote or Path(sumber).exists():
            con.execute(
                f"CREATE OR REPLACE TABLE {nama} AS SELECT * FROM read_parquet(?)",
                [sumber],
            )
    return con


def _tabel_ada(con: duckdb.DuckDBPyConnection, nama_tabel: str) -> bool:
    """Mengecek apakah tabel atau view tersedia di koneksi DuckDB aktif."""
    cur = con.cursor()
    try:
        rows = cur.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_name = ?
            LIMIT 1
            """,
            [nama_tabel],
        ).fetchall()
        return len(rows) > 0
    finally:
        cur.close()


def _execute_to_polars(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: list | None = None,
) -> pl.DataFrame:
    """Menjalankan kueri DuckDB secara thread-safe (pakai cursor) dan mengembalikan Polars DataFrame."""
    cur = con.cursor()
    try:
        if params:
            try:
                return cur.sql(sql, params=params).pl()
            except (AttributeError, Exception):
                return pl.from_arrow(cur.execute(sql, params).arrow())
        try:
            return cur.sql(sql).pl()
        except (AttributeError, Exception):
            return pl.from_arrow(cur.execute(sql).arrow())
    finally:
        cur.close()


def bangun_filter(
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
    col_tanggal: str = "timestamp",
    col_ticker: str = "ticker",
    pakai_subquery_cluster: bool = True,
) -> tuple[str, list]:
    """Menyusun klausa WHERE berparameter (`?`) yang aman dari SQL injection."""
    syarat: list[str] = []
    params: list = []

    if tickers:
        placeholders = ", ".join(["?"] * len(tickers))
        syarat.append(f"{col_ticker} IN ({placeholders})")
        params.extend(list(tickers))

    if tgl_awal is not None:
        syarat.append(f"{col_tanggal} >= ?")
        params.append(tgl_awal)

    if tgl_akhir is not None:
        syarat.append(f"{col_tanggal} <= ?")
        params.append(tgl_akhir)

    if clusters and pakai_subquery_cluster:
        placeholders = ", ".join(["?"] * len(clusters))
        syarat.append(
            f"{col_ticker} IN (SELECT ticker FROM profil_emiten WHERE cluster_label IN ({placeholders}))"
        )
        params.extend(list(clusters))

    where_clause = ("WHERE " + " AND ".join(syarat)) if syarat else ""
    return where_clause, params


def query_opsi_filter(con: duckdb.DuckDBPyConnection) -> dict:
    """Mengambil daftar opsi filter sidebar (kode saham, klaster, rentang tanggal)."""
    if _tabel_ada(con, "profil_emiten"):
        df_emiten = _execute_to_polars(
            con,
            """
            SELECT
                list(DISTINCT ticker ORDER BY ticker) AS tickers,
                list(DISTINCT cluster_label ORDER BY cluster_label) AS clusters
            FROM profil_emiten
            """,
        )
        row_emiten = df_emiten.row(0, named=True)
        tickers = row_emiten["tickers"] or []
        clusters = row_emiten["clusters"] or []
    else:
        df_t = _execute_to_polars(
            con,
            "SELECT list(DISTINCT ticker ORDER BY ticker) AS tickers FROM saham_harian",
        )
        tickers = df_t.row(0, named=True)["tickers"] or []
        clusters = []

    df_tgl = _execute_to_polars(
        con,
        "SELECT MIN(timestamp)::DATE AS tgl_min, MAX(timestamp)::DATE AS tgl_max FROM saham_harian",
    )
    row_tgl = df_tgl.row(0, named=True)

    return {
        "tickers": tickers,
        "clusters": clusters,
        "tgl_min": row_tgl["tgl_min"],
        "tgl_max": row_tgl["tgl_max"],
        "total_emiten": len(tickers),
    }


def query_kpi(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
) -> dict:
    """Menghitung metrik KPI utama pada kombinasi filter aktif menggunakan DuckDB."""
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    sql = f"""
        SELECT
            COUNT(*)::BIGINT AS total_observasi,
            COUNT(DISTINCT ticker)::BIGINT AS jumlah_emiten,
            ROUND(AVG(close), 2) AS rata_close,
            ROUND(AVG(CASE WHEN daily_return_pct BETWEEN -50 AND 50 THEN daily_return_pct END), 4) AS rata_return_pct,
            COALESCE(SUM(volume), 0)::DOUBLE AS total_volume,
            COALESCE(SUM(nilai_transaksi), 0)::DOUBLE AS total_nilai_transaksi,
            COALESCE(SUM(CASE WHEN is_outlier THEN 1 ELSE 0 END), 0)::BIGINT AS jumlah_outlier
        FROM saham_harian
        {where}
    """
    return _execute_to_polars(con, sql, params).row(0, named=True)


def query_tren_temporal(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    granularitas: str = "month",
    clusters: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Menghitung tren harga penutupan, return, dan volume per periode (day, week, month)."""
    if granularitas not in {"day", "week", "month"}:
        raise ValueError("granularitas harus salah satu dari: 'day', 'week', 'month'")

    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")

    # Optimasi: untuk granularitas bulanan, baca langsung tabel agregat_bulanan yang ringan
    if granularitas == "month" and _tabel_ada(con, "agregat_bulanan"):
        where, params = bangun_filter(
            tickers=tickers,
            tgl_awal=tgl_awal.replace(day=1) if tgl_awal else None,
            tgl_akhir=tgl_akhir,
            clusters=clusters if pakai_cluster else None,
            col_tanggal="periode_bulan",
            pakai_subquery_cluster=pakai_cluster,
        )
        sql = f"""
            SELECT
                periode_bulan AS periode,
                ROUND(SUM(avg_close * jumlah_hari) / NULLIF(SUM(jumlah_hari), 0), 2) AS rata_close,
                SUM(total_volume) AS total_volume,
                SUM(total_nilai_transaksi) AS total_nilai_transaksi,
                ROUND(SUM(COALESCE(avg_daily_return, 0) * jumlah_hari) / NULLIF(SUM(jumlah_hari), 0), 4) AS rata_return_pct,
                SUM(jumlah_hari)::BIGINT AS jumlah_observasi
            FROM agregat_bulanan
            {where}
            GROUP BY 1
            ORDER BY 1 ASC
        """
        return _execute_to_polars(con, sql, params)

    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    sql = f"""
        SELECT
            date_trunc('{granularitas}', timestamp)::DATE AS periode,
            ROUND(AVG(close), 2) AS rata_close,
            SUM(volume) AS total_volume,
            SUM(nilai_transaksi) AS total_nilai_transaksi,
            ROUND(AVG(CASE WHEN daily_return_pct BETWEEN -50 AND 50 THEN daily_return_pct END), 4) AS rata_return_pct,
            COUNT(*)::BIGINT AS jumlah_observasi
        FROM saham_harian
        {where}
        GROUP BY 1
        ORDER BY 1 ASC
    """
    return _execute_to_polars(con, sql, params)


def query_top_likuid(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    n: int = 15,
    clusters: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Mengambil Top-N emiten paling likuid berdasarkan akumulasi volume perdagangan."""
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    sql = f"""
        SELECT
            ticker,
            COUNT(*)::BIGINT AS hari_perdagangan,
            ROUND(SUM(volume) / 1e9, 3) AS total_volume_miliar,
            ROUND(SUM(nilai_transaksi) / 1e12, 3) AS total_nilai_triliun,
            ROUND(AVG(close), 2) AS rata_close
        FROM saham_harian
        {where}
        GROUP BY ticker
        ORDER BY total_volume_miliar DESC
        LIMIT ?
    """
    return _execute_to_polars(con, sql, params + [int(n)])


def query_distribusi_emiten(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
    max_rows: int = 30_000,
) -> pl.DataFrame:
    """Mengambil data terfilter (dibatasi max_rows) untuk Box Plot distribusi harga/return dan outlier."""
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    sql = f"""
        SELECT
            timestamp,
            ticker,
            close,
            CASE WHEN daily_return_pct BETWEEN -50 AND 50 THEN daily_return_pct END AS daily_return_pct,
            is_outlier
        FROM saham_harian
        {where}
        ORDER BY timestamp DESC
        LIMIT ?
    """
    return _execute_to_polars(con, sql, params + [int(max_rows)])


def query_siklus_hari(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Menghitung rata-rata return harian dan volume berdasarkan hari perdagangan (Senin-Jumat)."""
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    extra_filter = "AND isodow(timestamp) BETWEEN 1 AND 5" if where else "WHERE isodow(timestamp) BETWEEN 1 AND 5"
    sql = f"""
        SELECT
            isodow(timestamp)::INT AS hari_num,
            COUNT(*)::BIGINT AS jumlah_observasi,
            ROUND(AVG(CASE WHEN daily_return_pct BETWEEN -50 AND 50 THEN daily_return_pct END), 4) AS avg_return_pct,
            ROUND(AVG(volume), 0) AS avg_volume
        FROM saham_harian
        {where}
        {extra_filter}
        GROUP BY 1
        ORDER BY 1 ASC
    """
    df = _execute_to_polars(con, sql, params)
    if df.is_empty():
        return df.with_columns(pl.lit("", dtype=pl.String).alias("hari"))
    return df.with_columns(
        pl.col("hari_num").replace_strict(NAMA_HARI_ID, return_dtype=pl.String).alias("hari")
    )


def query_korelasi_ohlcv(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Menghitung matriks korelasi OHLCV langsung di DuckDB tanpa memuat data mentah ke RAM."""
    kolom = ["open", "high", "low", "close", "volume"]
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    ekspresi = [
        f"ROUND(CORR({a}, {b}), 3) AS {a}_{b}"
        for a in kolom
        for b in kolom
    ]
    sql = f"SELECT {', '.join(ekspresi)} FROM saham_harian {where}"
    row = _execute_to_polars(con, sql, params).row(0, named=True)

    data_mat = {"variabel": kolom}
    for b in kolom:
        data_mat[b] = [row[f"{a}_{b}"] for a in kolom]
    return pl.DataFrame(data_mat)


def query_profil_emiten(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    clusters: Sequence[str] | None = None,
    limit: int = 150,
) -> pl.DataFrame:
    """Mengambil ringkasan profil risiko-return dan label klaster K-Means per emiten."""
    if not _tabel_ada(con, "profil_emiten"):
        return pl.DataFrame()

    syarat: list[str] = []
    params: list = []
    if tickers:
        placeholders = ", ".join(["?"] * len(tickers))
        syarat.append(f"ticker IN ({placeholders})")
        params.extend(list(tickers))
    if clusters:
        placeholders = ", ".join(["?"] * len(clusters))
        syarat.append(f"cluster_label IN ({placeholders})")
        params.extend(list(clusters))

    where = ("WHERE " + " AND ".join(syarat)) if syarat else ""
    sql = f"""
        SELECT
            ticker,
            hari_aktif,
            avg_close,
            last_close,
            avg_daily_return,
            volatilitas_std,
            ROUND(total_volume / 1e9, 3) AS total_volume_miliar,
            jumlah_outlier,
            cluster_id,
            cluster_label
        FROM profil_emiten
        {where}
        ORDER BY total_volume DESC
        LIMIT ?
    """
    return _execute_to_polars(con, sql, params + [int(limit)])


def query_evaluasi_model(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Mengambil tren bulanan aktual vs prediksi volatilitas pada periode uji (2021-2023)."""
    if not _tabel_ada(con, "evaluasi_model"):
        return pl.DataFrame()

    syarat: list[str] = []
    params: list = []
    if tickers:
        placeholders = ", ".join(["?"] * len(tickers))
        syarat.append(f"ticker IN ({placeholders})")
        params.extend(list(tickers))

    where = ("WHERE " + " AND ".join(syarat)) if syarat else ""
    sql = f"""
        SELECT
            periode_bulan,
            ROUND(SUM(aktual_vol_5d * jumlah_observasi) / NULLIF(SUM(jumlah_observasi), 0), 4) AS aktual_vol_5d,
            ROUND(SUM(prediksi_hgb * jumlah_observasi) / NULLIF(SUM(jumlah_observasi), 0), 4) AS prediksi_hgb,
            ROUND(SUM(prediksi_ridge * jumlah_observasi) / NULLIF(SUM(jumlah_observasi), 0), 4) AS prediksi_ridge,
            SUM(jumlah_observasi)::BIGINT AS jumlah_observasi
        FROM evaluasi_model
        {where}
        GROUP BY 1
        ORDER BY 1 ASC
    """
    return _execute_to_polars(con, sql, params)


def query_metrik_model(con: duckdb.DuckDBPyConnection) -> pl.DataFrame:
    """Mengambil tabel metrik evaluasi model (RMSE, MAE, R2, Silhouette Score)."""
    if not _tabel_ada(con, "metrik_model"):
        return pl.DataFrame()
    return _execute_to_polars(con, "SELECT * FROM metrik_model")


def query_feature_importance(con: duckdb.DuckDBPyConnection) -> pl.DataFrame:
    """Mengambil skor permutation feature importance model prediksi volatilitas."""
    if not _tabel_ada(con, "feature_importance"):
        return pl.DataFrame()
    return _execute_to_polars(
        con,
        "SELECT * FROM feature_importance ORDER BY importance_mean DESC",
    )


def query_sampel_data(
    con: duckdb.DuckDBPyConnection,
    tickers: Sequence[str] | None = None,
    tgl_awal: date | None = None,
    tgl_akhir: date | None = None,
    clusters: Sequence[str] | None = None,
    limit: int = 1000,
) -> pl.DataFrame:
    """Mengambil cuplikan baris perdagangan terfilter (dibatasi LIMIT DuckDB)."""
    pakai_cluster = bool(clusters) and _tabel_ada(con, "profil_emiten")
    where, params = bangun_filter(
        tickers=tickers,
        tgl_awal=tgl_awal,
        tgl_akhir=tgl_akhir,
        clusters=clusters if pakai_cluster else None,
        pakai_subquery_cluster=pakai_cluster,
    )
    sql = f"""
        SELECT
            timestamp,
            ticker,
            open,
            high,
            low,
            close,
            volume,
            nilai_transaksi,
            daily_return_pct,
            is_outlier
        FROM saham_harian
        {where}
        ORDER BY timestamp DESC, nilai_transaksi DESC
        LIMIT ?
    """
    return _execute_to_polars(con, sql, params + [int(limit)])


def hitung_moving_average_polars(
    df: pl.DataFrame,
    col_name: str = "rata_close",
    window_size: int = 7,
) -> pl.DataFrame:
    """Menghitung rata-rata bergerak (moving average) menggunakan Polars Expressions."""
    if df.is_empty():
        return df.with_columns(pl.lit(None, dtype=pl.Float64).alias(f"ma_{window_size}"))
    return df.with_columns(
        pl.col(col_name)
        .rolling_mean(window_size=window_size, min_samples=1)
        .round(2)
        .alias(f"ma_{window_size}")
    )


def deteksi_anomali_iqr_polars(
    df: pl.DataFrame,
    col_name: str = "daily_return_pct",
    multiplier: float = 1.5,
) -> pl.DataFrame:
    """Mendeteksi data pencilan (outlier) menggunakan metode Interquartile Range (IQR) di Polars."""
    if df.is_empty():
        return df.with_columns(pl.lit(False, dtype=pl.Boolean).alias("is_outlier_iqr"))

    q1 = df[col_name].quantile(0.25)
    q3 = df[col_name].quantile(0.75)
    if q1 is None or q3 is None:
        return df.with_columns(pl.lit(False, dtype=pl.Boolean).alias("is_outlier_iqr"))

    iqr = q3 - q1
    lower_bound = q1 - (multiplier * iqr)
    upper_bound = q3 + (multiplier * iqr)

    return df.with_columns(
        ((pl.col(col_name) < lower_bound) | (pl.col(col_name) > upper_bound))
        .fill_null(False)
        .alias("is_outlier_iqr")
    )
