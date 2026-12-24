"""Pipeline ELT dan pemodelan offline untuk Dataset Saham Indonesia (BEI / IHSG).

Alur kerja:
1. Membaca 824 file CSV harian secara lazy (out-of-core) menggunakan Polars `scan_csv`.
2. Validasi kualitas data, deduplikasi berdasarkan (ticker, timestamp), perhitungan
   fitur turunan (daily_return_pct, rentang_intraday_pct, nilai_transaksi), dan
   deteksi anomali return berbasis IQR per emiten.
3. Menyimpan lapisan Parquet terkompresi ZSTD di `data/processed/`:
   - ihsg_daily_clean.parquet     : data bersih harian terurut (timestamp, ticker)
   - ihsg_monthly_agg.parquet     : agregat bulanan per emiten untuk akselerasi tren
   - ihsg_emiten_profile.parquet  : profil risiko-return-likuiditas + hasil K-Means clustering
   - ihsg_model_eval.parquet      : perbandingan aktual vs prediksi volatilitas (uji 2021-2023)
   - ihsg_model_metrics.parquet   : metrik evaluasi model (RMSE, MAE, R2, Silhouette Score)
   - ihsg_feature_importance.parquet : kontribusi fitur model prediksi volatilitas

Contoh penggunaan:
    python src/pipeline.py
    python src/pipeline.py --raw-dir "../tugas1-abd-2026/data/raw/daily"
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

LOG = logging.getLogger("pipeline")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RAW_DIR = PROJECT_ROOT / "data" / "raw" / "daily"
DEFAULT_OUT_DIR = PROJECT_ROOT / "data" / "processed"

KOLOM_HARGA = ["open", "low", "high", "close"]
FITUR_MODEL = [
    "abs_return_lag1",
    "vol_5d",
    "vol_20d",
    "rentang_intraday_pct",
    "ma_ratio_7_30",
    "log_volume",
]
TAHUN_BATAS_UJI = 2021
MAX_TRAIN_SAMPLES = 300_000


def bangun_lazy_bersih(raw_dir: Path) -> pl.LazyFrame:
    """Membangun LazyFrame Polars untuk membaca dan membersihkan seluruh CSV emiten."""
    pola_csv = (Path(raw_dir) / "*.csv").as_posix()
    lf = (
        pl.scan_csv(
            pola_csv,
            schema_overrides={
                "timestamp": pl.String,
                "open": pl.Float64,
                "low": pl.Float64,
                "high": pl.Float64,
                "close": pl.Float64,
                "volume": pl.Float64,
            },
            ignore_errors=True,
            include_file_paths="file_path",
        )
        .with_columns(
            pl.col("file_path")
            .str.replace_all("\\\\", "/")
            .str.split("/")
            .list.last()
            .str.replace(r"\.csv$", "")
            .str.to_uppercase()
            .alias("ticker"),
            pl.col("timestamp").str.to_date("%Y-%m-%d", strict=False).alias("timestamp"),
        )
        .drop("file_path")
    )
    return bersihkan_dan_validasi(lf)


def bersihkan_dan_validasi(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Menerapkan aturan kualitas data, deduplikasi, fitur turunan, dan penandaan outlier IQR.

    Berbeda dengan Tugas 1 yang memakai global clipping pada harga close, pipeline ini
    mempertahankan harga asli saham bluechip dan memvalidasi konsistensi OHLC serta
    menandai anomali berbasis IQR pada daily_return_pct per emiten.
    """
    bersih = (
        lf.filter(
            pl.col("timestamp").is_not_null()
            & pl.col("ticker").is_not_null()
            & (pl.col("ticker") != "")
            & pl.col("open").is_not_null()
            & pl.col("high").is_not_null()
            & pl.col("low").is_not_null()
            & pl.col("close").is_not_null()
            & pl.col("volume").is_not_null()
            & (pl.col("open") > 0)
            & (pl.col("low") > 0)
            & (pl.col("high") > 0)
            & (pl.col("close") > 0)
            & (pl.col("high") >= pl.col("low"))
            & (pl.col("volume") >= 0)
        )
        .unique(subset=["ticker", "timestamp"], keep="first")
        .sort(["ticker", "timestamp"])
        .with_columns(
            (pl.col("close") * pl.col("volume")).alias("nilai_transaksi"),
            (
                (pl.col("close") - pl.col("close").shift(1).over("ticker"))
                / pl.col("close").shift(1).over("ticker")
                * 100.0
            )
            .round(4)
            .alias("daily_return_pct"),
            (((pl.col("high") - pl.col("low")) / pl.col("open")) * 100.0)
            .round(4)
            .alias("rentang_intraday_pct"),
        )
        .with_columns(
            pl.col("daily_return_pct").quantile(0.25).over("ticker").alias("_q1"),
            pl.col("daily_return_pct").quantile(0.75).over("ticker").alias("_q3"),
        )
        .with_columns(
            (
                pl.col("daily_return_pct").is_not_null()
                & (
                    (pl.col("daily_return_pct") < (pl.col("_q1") - 1.5 * (pl.col("_q3") - pl.col("_q1"))))
                    | (pl.col("daily_return_pct") > (pl.col("_q3") + 1.5 * (pl.col("_q3") - pl.col("_q1"))))
                )
            )
            .fill_null(False)
            .alias("is_outlier")
        )
        .drop(["_q1", "_q3"])
    )
    return bersih


def simpan_parquet_terurut_duckdb(
    df_daily: pl.DataFrame, out_path: Path, row_group_size: int = 100_000
) -> None:
    """Menulis Parquet terurut berdasarkan (timestamp, ticker) dengan kompresi ZSTD via DuckDB."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".tmp.parquet")
    con = duckdb.connect()
    try:
        con.register("daily_clean", df_daily)
        con.execute(
            f"""
            COPY (
                SELECT
                    timestamp,
                    ticker,
                    open,
                    low,
                    high,
                    close,
                    volume,
                    nilai_transaksi,
                    daily_return_pct,
                    rentang_intraday_pct,
                    is_outlier
                FROM daily_clean
                ORDER BY timestamp, ticker
            ) TO '{tmp_path.as_posix()}' (
                FORMAT parquet,
                COMPRESSION zstd,
                ROW_GROUP_SIZE {int(row_group_size)}
            )
            """
        )
    finally:
        con.close()
    tmp_path.replace(out_path)


def bangun_agregat_bulanan(df_daily: pl.DataFrame) -> pl.DataFrame:
    """Membangun tabel agregat bulanan per emiten untuk akselerasi query tren di dashboard."""
    return (
        df_daily.with_columns(pl.col("timestamp").dt.truncate("1mo").alias("periode_bulan"))
        .group_by(["periode_bulan", "ticker"])
        .agg(
            pl.len().alias("jumlah_hari"),
            pl.col("close").mean().round(2).alias("avg_close"),
            pl.col("close").min().round(2).alias("min_close"),
            pl.col("close").max().round(2).alias("max_close"),
            pl.col("volume").sum().alias("total_volume"),
            pl.col("nilai_transaksi").sum().alias("total_nilai_transaksi"),
            pl.col("daily_return_pct").clip(-50.0, 50.0).mean().round(4).alias("avg_daily_return"),
            pl.col("daily_return_pct").clip(-50.0, 50.0).std().round(4).alias("volatilitas_return"),
            pl.col("is_outlier").sum().alias("jumlah_outlier"),
        )
        .sort(["periode_bulan", "ticker"])
    )


def bangun_profil_dan_clustering_emiten(
    df_daily: pl.DataFrame, n_clusters: int = 4
) -> tuple[pl.DataFrame, dict]:
    """Menghitung ringkasan profil tiap emiten lalu mengelompokkannya dengan K-Means."""
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    from sklearn.preprocessing import StandardScaler

    profil = (
        df_daily.sort(["ticker", "timestamp"])
        .group_by("ticker")
        .agg(
            pl.len().alias("hari_aktif"),
            pl.col("timestamp").min().alias("tgl_awal"),
            pl.col("timestamp").max().alias("tgl_akhir"),
            pl.col("close").mean().round(2).alias("avg_close"),
            pl.col("close").last().round(2).alias("last_close"),
            pl.col("daily_return_pct").clip(-50.0, 50.0).mean().round(4).alias("avg_daily_return"),
            pl.col("daily_return_pct").clip(-50.0, 50.0).std().round(4).alias("volatilitas_std"),
            pl.col("volume").mean().round(2).alias("avg_volume"),
            pl.col("volume").sum().alias("total_volume"),
            pl.col("nilai_transaksi").sum().alias("total_nilai_transaksi"),
            pl.col("is_outlier").sum().alias("jumlah_outlier"),
        )
        .filter(
            pl.col("avg_daily_return").is_not_null()
            & pl.col("volatilitas_std").is_not_null()
            & (pl.col("hari_aktif") >= 20)
        )
        .sort("total_volume", descending=True)
    )

    k_efektif = min(n_clusters, max(2, profil.height - 1))
    fitur_mat = np.column_stack(
        [
            profil["avg_daily_return"].to_numpy().astype(np.float32),
            profil["volatilitas_std"].to_numpy().astype(np.float32),
            np.log1p(profil["avg_volume"].to_numpy().astype(np.float64)).astype(np.float32),
            np.log1p(profil["avg_close"].to_numpy().astype(np.float64)).astype(np.float32),
        ]
    )
    fitur_mat = np.nan_to_num(fitur_mat, nan=0.0, posinf=0.0, neginf=0.0)

    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(fitur_mat)

    kmeans = KMeans(n_clusters=k_efektif, random_state=42, n_init=10)
    labels_raw = kmeans.fit_predict(x_scaled)
    sil_score = float(silhouette_score(x_scaled, labels_raw)) if profil.height > k_efektif else 0.0

    # Urutkan nomor klaster berdasarkan rata-rata volatilitas agar label konsisten
    urutan_vol = []
    for cid in range(k_efektif):
        mask = labels_raw == cid
        urutan_vol.append((cid, float(np.mean(fitur_mat[mask, 1])), float(np.mean(fitur_mat[mask, 2]))))
    urutan_vol.sort(key=lambda item: item[1])

    daftar_nama = [
        "Stabil / Risiko Rendah",
        "Moderat / Likuid",
        "Dinamis / Risiko Menengah",
        "Volatil / Risiko Tinggi",
    ]
    peta_id = {cid: idx for idx, (cid, _, _) in enumerate(urutan_vol)}
    peta_label = {idx: daftar_nama[min(idx, len(daftar_nama) - 1)] for idx in range(k_efektif)}

    cluster_id = [peta_id[int(c)] for c in labels_raw]
    cluster_label = [peta_label[c] for c in cluster_id]

    profil = profil.with_columns(
        pl.Series("cluster_id", cluster_id, dtype=pl.Int32),
        pl.Series("cluster_label", cluster_label, dtype=pl.String),
    )

    metrik_cluster = {
        "model_name": f"K-Means Clustering (k={k_efektif})",
        "task": "Segmentasi Profil Risiko-Return Emiten",
        "train_rows": int(profil.height),
        "test_rows": 0,
        "rmse": None,
        "mae": None,
        "r2": None,
        "silhouette_score": round(sil_score, 4),
        "catatan": "Fitur terstandarisasi: avg_daily_return, volatilitas_std, log(avg_volume), log(avg_close)",
    }
    return profil, metrik_cluster


def latih_dan_evaluasi_model_volatilitas(
    df_daily: pl.DataFrame,
    tahun_batas_uji: int = TAHUN_BATAS_UJI,
    max_train_samples: int = MAX_TRAIN_SAMPLES,
) -> tuple[pl.DataFrame, list[dict], pl.DataFrame]:
    """Melatih model prediksi volatilitas 5 hari ke depan dengan split temporal (anti leakage).

    Data latih: tahun < tahun_batas_uji (2001-2020)
    Data uji  : tahun >= tahun_batas_uji (2021-2023)
    Membandingkan baseline Ridge vs HistGradientBoostingRegressor pada array float32 hemat memori.
    """
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.inspection import permutation_importance
    from sklearn.linear_model import Ridge
    from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    df_feat = (
        df_daily.sort(["ticker", "timestamp"])
        .with_columns(
            pl.col("daily_return_pct").clip(-35.0, 35.0).alias("_ret"),
        )
        .with_columns(
            pl.col("_ret").abs().shift(1).over("ticker").alias("abs_return_lag1"),
            pl.col("_ret").rolling_std(window_size=5).over("ticker").alias("vol_5d"),
            pl.col("_ret").rolling_std(window_size=20).over("ticker").alias("vol_20d"),
            (
                pl.col("close").rolling_mean(window_size=7).over("ticker")
                / pl.col("close").rolling_mean(window_size=30).over("ticker")
                - 1.0
            ).alias("ma_ratio_7_30"),
            pl.col("volume").log1p().alias("log_volume"),
            # Target: volatilitas 5 hari ke depan (di-shift mundur agar tidak bocor ke fitur)
            pl.col("_ret")
            .rolling_std(window_size=5)
            .shift(-5)
            .over("ticker")
            .alias("target_vol_5d"),
        )
        .select(
            ["timestamp", "ticker", *FITUR_MODEL, "target_vol_5d"]
        )
        .drop_nulls()
        .filter(
            pl.col("target_vol_5d").is_finite()
            & (pl.col("target_vol_5d") <= 25.0)
            & pl.col("vol_5d").is_finite()
            & pl.col("vol_20d").is_finite()
            & pl.col("ma_ratio_7_30").is_finite()
            & pl.col("rentang_intraday_pct").is_finite()
            & (pl.col("rentang_intraday_pct") <= 50.0)
        )
    )

    df_train = df_feat.filter(pl.col("timestamp").dt.year() < tahun_batas_uji)
    df_test = df_feat.filter(pl.col("timestamp").dt.year() >= tahun_batas_uji)

    # Fallback jika dataset pengujian sangat kecil (misalnya pada unit test sintetis)
    if df_train.height < 50 or df_test.height < 20:
        batas = int(df_feat.height * 0.8)
        df_train = df_feat.slice(0, batas)
        df_test = df_feat.slice(batas)

    if df_train.height > max_train_samples:
        df_train = df_train.sample(n=max_train_samples, seed=42)

    x_train = df_train.select(FITUR_MODEL).to_numpy().astype(np.float32)
    y_train = df_train["target_vol_5d"].to_numpy().astype(np.float32)
    x_test = df_test.select(FITUR_MODEL).to_numpy().astype(np.float32)
    y_test = df_test["target_vol_5d"].to_numpy().astype(np.float32)

    # 1. Baseline: Ridge Regression
    ridge = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    ridge.fit(x_train, y_train)
    pred_ridge = np.clip(ridge.predict(x_test), 0.0, None)

    # 2. Model Utama: HistGradientBoostingRegressor (cepat & hemat memori untuk data besar)
    hgb = HistGradientBoostingRegressor(
        max_iter=150,
        max_depth=6,
        learning_rate=0.06,
        min_samples_leaf=50,
        random_state=42,
    )
    hgb.fit(x_train, y_train)
    pred_hgb = np.clip(hgb.predict(x_test), 0.0, None)

    metrik_list = [
        {
            "model_name": "Ridge Regression (Baseline)",
            "task": "Prediksi Volatilitas 5 Hari ke Depan",
            "train_rows": int(len(y_train)),
            "test_rows": int(len(y_test)),
            "rmse": round(float(root_mean_squared_error(y_test, pred_ridge)), 4),
            "mae": round(float(mean_absolute_error(y_test, pred_ridge)), 4),
            "r2": round(float(r2_score(y_test, pred_ridge)), 4),
            "silhouette_score": None,
            "catatan": f"Split temporal: latih < {tahun_batas_uji}, uji >= {tahun_batas_uji}",
        },
        {
            "model_name": "HistGradientBoostingRegressor",
            "task": "Prediksi Volatilitas 5 Hari ke Depan",
            "train_rows": int(len(y_train)),
            "test_rows": int(len(y_test)),
            "rmse": round(float(root_mean_squared_error(y_test, pred_hgb)), 4),
            "mae": round(float(mean_absolute_error(y_test, pred_hgb)), 4),
            "r2": round(float(r2_score(y_test, pred_hgb)), 4),
            "silhouette_score": None,
            "catatan": f"Split temporal: latih < {tahun_batas_uji}, uji >= {tahun_batas_uji}, array float32",
        },
    ]

    # Permutation importance pada sampel data uji agar cepat
    n_imp = min(20_000, len(y_test))
    rng = np.random.default_rng(42)
    idx_imp = rng.choice(len(y_test), size=n_imp, replace=False) if len(y_test) > n_imp else np.arange(len(y_test))
    perm = permutation_importance(
        hgb, x_test[idx_imp], y_test[idx_imp], n_repeats=5, random_state=42, scoring="neg_root_mean_squared_error"
    )
    df_importance = pl.DataFrame(
        {
            "fitur": FITUR_MODEL,
            "importance_mean": [round(float(v), 5) for v in perm.importances_mean],
            "importance_std": [round(float(v), 5) for v in perm.importances_std],
        }
    ).sort("importance_mean", descending=True)

    # Ringkasan bulanan aktual vs prediksi di data uji (ringan untuk dashboard)
    df_eval_bulanan = (
        df_test.select(["timestamp", "ticker"])
        .with_columns(
            pl.col("timestamp").dt.truncate("1mo").alias("periode_bulan"),
            pl.Series("aktual_vol_5d", y_test.astype(np.float64)),
            pl.Series("prediksi_hgb", pred_hgb.astype(np.float64)),
            pl.Series("prediksi_ridge", pred_ridge.astype(np.float64)),
        )
        .group_by(["periode_bulan", "ticker"])
        .agg(
            pl.len().alias("jumlah_observasi"),
            pl.col("aktual_vol_5d").mean().round(4).alias("aktual_vol_5d"),
            pl.col("prediksi_hgb").mean().round(4).alias("prediksi_hgb"),
            pl.col("prediksi_ridge").mean().round(4).alias("prediksi_ridge"),
        )
        .sort(["periode_bulan", "ticker"])
    )

    return df_eval_bulanan, metrik_list, df_importance


def jalankan_pipeline(raw_dir: Path = DEFAULT_RAW_DIR, out_dir: Path = DEFAULT_OUT_DIR) -> dict:
    """Menjalankan seluruh tahapan pipeline ELT dan pemodelan offline."""
    t0 = time.perf_counter()
    raw_dir = Path(raw_dir)
    out_dir = Path(out_dir)

    csv_files = list(raw_dir.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(
            f"Tidak ditemukan file *.csv di {raw_dir}. "
            "Jalankan `python scripts/unduh_data.py` terlebih dahulu."
        )

    LOG.info("Membaca %d file CSV dari %s secara lazy dengan Polars...", len(csv_files), raw_dir)
    df_daily = bangun_lazy_bersih(raw_dir).collect()
    LOG.info(
        "Data bersih: %s baris, %d emiten (%s s.d. %s)",
        f"{df_daily.height:,}",
        df_daily["ticker"].n_unique(),
        df_daily["timestamp"].min(),
        df_daily["timestamp"].max(),
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    path_daily = out_dir / "ihsg_daily_clean.parquet"
    simpan_parquet_terurut_duckdb(df_daily, path_daily)
    LOG.info("Tersimpan: %s (%.2f MB)", path_daily.name, path_daily.stat().st_size / 1e6)

    df_monthly = bangun_agregat_bulanan(df_daily)
    path_monthly = out_dir / "ihsg_monthly_agg.parquet"
    df_monthly.write_parquet(path_monthly, compression="zstd")
    LOG.info("Tersimpan: %s (%s baris)", path_monthly.name, f"{df_monthly.height:,}")

    df_profile, metrik_cluster = bangun_profil_dan_clustering_emiten(df_daily)
    path_profile = out_dir / "ihsg_emiten_profile.parquet"
    df_profile.write_parquet(path_profile, compression="zstd")
    LOG.info(
        "Tersimpan: %s (%d emiten, Silhouette=%.4f)",
        path_profile.name,
        df_profile.height,
        metrik_cluster["silhouette_score"],
    )

    df_eval, metrik_reg, df_imp = latih_dan_evaluasi_model_volatilitas(df_daily)
    path_eval = out_dir / "ihsg_model_eval.parquet"
    df_eval.write_parquet(path_eval, compression="zstd")

    df_metrics = pl.DataFrame(metrik_reg + [metrik_cluster])
    path_metrics = out_dir / "ihsg_model_metrics.parquet"
    df_metrics.write_parquet(path_metrics, compression="zstd")

    path_imp = out_dir / "ihsg_feature_importance.parquet"
    df_imp.write_parquet(path_imp, compression="zstd")

    for row in df_metrics.iter_rows(named=True):
        LOG.info(
            "Model: %-30s | RMSE=%s | MAE=%s | R2=%s | Sil=%s",
            row["model_name"],
            row["rmse"],
            row["mae"],
            row["r2"],
            row["silhouette_score"],
        )

    durasi = time.perf_counter() - t0
    LOG.info("Pipeline selesai dalam %.2f detik.", durasi)
    return {
        "baris_bersih": df_daily.height,
        "emiten_unik": df_daily["ticker"].n_unique(),
        "baris_bulanan": df_monthly.height,
        "durasi_detik": round(durasi, 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pipeline ELT & pemodelan offline dataset Saham Indonesia (BEI / IHSG)."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help="Folder sumber berisi file CSV harian (default: data/raw/daily)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Folder tujuan file Parquet olahan (default: data/processed)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        jalankan_pipeline(args.raw_dir, args.out_dir)
    except Exception as exc:
        LOG.error("Pipeline gagal: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
