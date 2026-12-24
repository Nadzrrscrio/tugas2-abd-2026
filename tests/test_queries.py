"""Unit test untuk src/queries.py, src/pipeline.py, dan src/utils.py.

Jalankan dari akar repositori:
    python -m pytest -q

Seluruh test memakai data sintetis kecil di memori sehingga berjalan cepat di GitHub Actions
tanpa perlu mengunduh dataset mentah.
"""

from datetime import date, timedelta
from pathlib import Path

import duckdb
import polars as pl
import pytest

from src import pipeline as p
from src import queries as q
from src import utils as u


@pytest.fixture
def con():
    """Membuat database DuckDB in-memory berisi tabel mini saham BEI untuk pengujian."""
    conn = duckdb.connect()
    conn.execute(
        """
        CREATE TABLE saham_harian AS
        WITH dasar AS (
            SELECT
                (DATE '2022-01-03' + INTERVAL (i % 60) DAYS)::DATE AS timestamp,
                CASE (i // 60)::INT
                    WHEN 0 THEN 'BBCA'
                    WHEN 1 THEN 'BBRI'
                    ELSE 'TLKM'
                END AS ticker,
                1000.0 + (i // 60)::INT * 2500.0 + (i % 60) * 15.0 AS close,
                (i % 60 + 1) * 1000000.0 * ((i // 60)::INT + 1) AS volume,
                ((i % 7) - 3) * 0.5 AS daily_return_pct,
                CASE WHEN (i % 60) = 59 THEN TRUE ELSE FALSE END AS is_outlier
            FROM range(180) t(i)
        )
        SELECT
            timestamp,
            ticker,
            close - 10.0 AS open,
            close - 25.0 AS low,
            close + 25.0 AS high,
            close,
            volume,
            close * volume AS nilai_transaksi,
            daily_return_pct,
            ROUND((50.0 / (close - 10.0)) * 100.0, 4) AS rentang_intraday_pct,
            is_outlier
        FROM dasar
        """
    )

    conn.execute(
        """
        CREATE TABLE agregat_bulanan AS
        SELECT
            date_trunc('month', timestamp)::DATE AS periode_bulan,
            ticker,
            COUNT(*)::BIGINT AS jumlah_hari,
            ROUND(AVG(close), 2) AS avg_close,
            MIN(close) AS min_close,
            MAX(close) AS max_close,
            SUM(volume) AS total_volume,
            SUM(nilai_transaksi) AS total_nilai_transaksi,
            ROUND(AVG(daily_return_pct), 4) AS avg_daily_return,
            ROUND(STDDEV(daily_return_pct), 4) AS volatilitas_return,
            SUM(CASE WHEN is_outlier THEN 1 ELSE 0 END)::BIGINT AS jumlah_outlier
        FROM saham_harian
        GROUP BY 1, 2
        """
    )

    conn.execute(
        """
        CREATE TABLE profil_emiten AS
        SELECT * FROM (VALUES
            ('BBCA', 60, DATE '2022-01-03', DATE '2022-03-03', 1442.5, 1885.0, 0.05, 1.0, 30500000.0, 1830000000.0, 2.6e12, 1, 0, 'Stabil / Risiko Rendah'),
            ('BBRI', 60, DATE '2022-01-03', DATE '2022-03-03', 3942.5, 4385.0, 0.12, 1.5, 61000000.0, 3660000000.0, 1.4e13, 1, 1, 'Moderat / Likuid'),
            ('TLKM', 60, DATE '2022-01-03', DATE '2022-03-03', 6442.5, 6885.0, 0.20, 2.5, 91500000.0, 5490000000.0, 3.5e13, 1, 2, 'Volatil / Risiko Tinggi')
        ) AS t(
            ticker, hari_aktif, tgl_awal, tgl_akhir, avg_close, last_close,
            avg_daily_return, volatilitas_std, avg_volume, total_volume,
            total_nilai_transaksi, jumlah_outlier, cluster_id, cluster_label
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE evaluasi_model AS
        SELECT * FROM (VALUES
            (DATE '2022-01-01', 'BBCA', 20, 1.25, 1.20, 1.30),
            (DATE '2022-02-01', 'BBCA', 20, 1.40, 1.35, 1.45),
            (DATE '2022-01-01', 'BBRI', 20, 1.80, 1.75, 1.90)
        ) AS t(periode_bulan, ticker, jumlah_observasi, aktual_vol_5d, prediksi_hgb, prediksi_ridge)
        """
    )

    conn.execute(
        """
        CREATE TABLE metrik_model AS
        SELECT * FROM (VALUES
            ('HistGradientBoostingRegressor', 'Prediksi Volatilitas 5 Hari ke Depan', 1000, 300, 0.45, 0.31, 0.62, NULL, 'Split temporal'),
            ('K-Means Clustering (k=3)', 'Segmentasi Profil Risiko-Return Emiten', 3, 0, NULL, NULL, NULL, 0.54, 'StandardScaler')
        ) AS t(model_name, task, train_rows, test_rows, rmse, mae, r2, silhouette_score, catatan)
        """
    )

    conn.execute(
        """
        CREATE TABLE feature_importance AS
        SELECT * FROM (VALUES
            ('vol_5d', 0.32, 0.01),
            ('vol_20d', 0.21, 0.02)
        ) AS t(fitur, importance_mean, importance_std)
        """
    )
    yield conn
    conn.close()


def test_bangun_filter_berparameter_aman():
    where, params = q.bangun_filter(
        tickers=["BBCA", "BBRI'; DROP TABLE saham_harian; --"],
        tgl_awal=date(2022, 1, 1),
        tgl_akhir=date(2022, 12, 31),
        clusters=["Stabil / Risiko Rendah"],
    )
    assert "DROP TABLE" not in where
    assert where.count("?") == 5
    assert params[0] == "BBCA"
    assert params[2] == date(2022, 1, 1)


def test_query_opsi_filter(con):
    opsi = q.query_opsi_filter(con)
    assert opsi["tickers"] == ["BBCA", "BBRI", "TLKM"]
    assert len(opsi["clusters"]) == 3
    assert opsi["total_emiten"] == 3
    assert opsi["tgl_min"] == date(2022, 1, 3)


def test_query_kpi_terfilter_dan_kosong(con):
    kpi_all = q.query_kpi(con)
    assert kpi_all["total_observasi"] == 180
    assert kpi_all["jumlah_emiten"] == 3
    assert kpi_all["jumlah_outlier"] == 3

    kpi_bbca = q.query_kpi(con, tickers=["BBCA"])
    assert kpi_bbca["total_observasi"] == 60
    assert kpi_bbca["jumlah_emiten"] == 1

    kpi_kosong = q.query_kpi(con, tickers=["TIDAK_ADA"])
    assert kpi_kosong["total_observasi"] == 0
    assert kpi_kosong["total_volume"] == 0


def test_query_tren_temporal_terurut_dan_validasi(con):
    tren_bulan = q.query_tren_temporal(con, granularitas="month")
    assert tren_bulan.height >= 2
    assert tren_bulan["periode"].is_sorted()

    tren_hari = q.query_tren_temporal(con, tickers=["BBCA"], granularitas="day")
    assert tren_hari.height == 60
    assert tren_hari["periode"].is_sorted()

    with pytest.raises(ValueError):
        q.query_tren_temporal(con, granularitas="year")


def test_query_top_likuid_dan_sampel_limit(con):
    top2 = q.query_top_likuid(con, n=2)
    assert top2.height == 2
    assert top2["ticker"][0] == "TLKM"
    assert top2["total_volume_miliar"][0] >= top2["total_volume_miliar"][1]

    sampel = q.query_sampel_data(con, limit=15)
    assert sampel.height == 15


def test_query_siklus_hari_dan_korelasi_ohlcv(con):
    siklus = q.query_siklus_hari(con)
    assert siklus.height == 5
    assert siklus["hari"].to_list() == ["Senin", "Selasa", "Rabu", "Kamis", "Jumat"]

    corr = q.query_korelasi_ohlcv(con)
    assert corr.height == 5
    assert corr["close"][3] == pytest.approx(1.0)


def test_query_profil_dan_model_evaluasi(con):
    profil = q.query_profil_emiten(con, clusters=["Stabil / Risiko Rendah"])
    assert profil.height == 1
    assert profil["ticker"][0] == "BBCA"

    eval_df = q.query_evaluasi_model(con, tickers=["BBCA"])
    assert eval_df.height == 2
    assert eval_df["periode_bulan"].is_sorted()

    metrik = q.query_metrik_model(con)
    assert metrik.height == 2

    imp = q.query_feature_importance(con)
    assert imp["fitur"][0] == "vol_5d"


def test_polars_moving_average_dan_iqr():
    df = pl.DataFrame(
        {
            "rata_close": [100.0, 110.0, 120.0, 130.0, 140.0],
            "daily_return_pct": [0.1, 0.2, -0.1, 0.15, 25.0],
        }
    )
    df_ma = q.hitung_moving_average_polars(df, col_name="rata_close", window_size=3)
    assert "ma_3" in df_ma.columns
    assert df_ma["ma_3"][2] == pytest.approx(110.0)

    df_iqr = q.deteksi_anomali_iqr_polars(df, col_name="daily_return_pct")
    assert bool(df_iqr["is_outlier_iqr"][-1]) is True
    assert bool(df_iqr["is_outlier_iqr"][0]) is False

    df_empty = pl.DataFrame({"rata_close": pl.Series([], dtype=pl.Float64)})
    assert q.hitung_moving_average_polars(df_empty, window_size=7).is_empty()


def test_pipeline_validasi_kualitas_dan_tanpa_global_clipping():
    tgl_awal = date(2022, 1, 1)
    baris = [
        # Valid bluechip harga > 2117 (tidak boleh terpotong global clipping)
        {"timestamp": tgl_awal, "ticker": "BBCA", "open": 8000.0, "low": 7950.0, "high": 8100.0, "close": 8050.0, "volume": 10000.0},
        {"timestamp": tgl_awal + timedelta(days=1), "ticker": "BBCA", "open": 8050.0, "low": 8000.0, "high": 8200.0, "close": 8150.0, "volume": 12000.0},
        # Duplikat (ticker, timestamp) harus dibuang
        {"timestamp": tgl_awal + timedelta(days=1), "ticker": "BBCA", "open": 8050.0, "low": 8000.0, "high": 8200.0, "close": 8150.0, "volume": 12000.0},
        # Harga tidak valid (close <= 0) harus dibuang
        {"timestamp": tgl_awal + timedelta(days=2), "ticker": "BBCA", "open": 8000.0, "low": 0.0, "high": 8100.0, "close": 0.0, "volume": 5000.0},
        # High < Low tidak konsisten harus dibuang
        {"timestamp": tgl_awal + timedelta(days=3), "ticker": "BBCA", "open": 8000.0, "low": 8200.0, "high": 7900.0, "close": 8100.0, "volume": 5000.0},
    ]
    lf = pl.DataFrame(baris).lazy()
    hasil = p.bersihkan_dan_validasi(lf).collect()

    assert hasil.height == 2
    assert hasil["close"].max() == 8150.0
    assert "nilai_transaksi" in hasil.columns
    assert "daily_return_pct" in hasil.columns
    assert "is_outlier" in hasil.columns


def test_sumber_parquet_hf_dan_lokal():
    url_hf = q.sumber_parquet("saham_harian", hf_dataset="Nadzrrscrio/ihsg-stock-processed")
    assert url_hf == "hf://datasets/Nadzrrscrio/ihsg-stock-processed/ihsg_daily_clean.parquet"

    path_lokal = q.sumber_parquet("saham_harian", hf_dataset="", local_dir=Path("data/processed"))
    assert path_lokal.endswith("data/processed/ihsg_daily_clean.parquet")


def test_utils_formatting():
    assert u.format_rupiah(1500000) == "Rp 1.500.000"
    assert u.format_rupiah(None) == "Rp 0"
    assert u.format_angka_ringkas(2_500_000_000) == "2.50 B"
    assert u.format_persen(1.234, show_sign=True) == "+1.23%"
    assert u.hitung_delta_persen(120, 100) == "+20.0% vs periode sebelumnya"
    assert u.hitung_delta_persen(100, 0) is None
