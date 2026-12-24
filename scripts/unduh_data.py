"""Skrip pengunduhan dan penyiapan dataset mentah Saham Indonesia (IHSG / BEI).

Mendukung dua cara:
1. Mengunduh langsung dari Kaggle (`muamkh/ihsgstockdata`) menggunakan Kaggle CLI.
2. Menyalin folder `daily/` dari direktori lokal (misalnya hasil unduhan Tugas 1).

Contoh penggunaan:
    python scripts/unduh_data.py
    python scripts/unduh_data.py --dari-lokal "../tugas1-abd-2026/data/raw/daily"
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RAW_DIR = PROJECT_ROOT / "data" / "raw"
KAGGLE_DATASET = "muamkh/ihsgstockdata"


def salin_dari_lokal(sumber_daily: Path, tujuan_raw: Path) -> Path:
    """Menyalin file CSV harian dari folder lokal ke data/raw/daily/."""
    sumber_daily = Path(sumber_daily).resolve()
    if not sumber_daily.exists():
        raise FileNotFoundError(f"Folder sumber tidak ditemukan: {sumber_daily}")

    csv_files = list(sumber_daily.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"Tidak ada file *.csv di folder: {sumber_daily}")

    tujuan_daily = Path(tujuan_raw) / "daily"
    tujuan_daily.mkdir(parents=True, exist_ok=True)

    disalin = 0
    for src_file in csv_files:
        dst_file = tujuan_daily / src_file.name
        if not dst_file.exists():
            shutil.copy2(src_file, dst_file)
            disalin += 1

    print(
        f"Selesai: {len(csv_files)} file CSV tersedia di {tujuan_daily} "
        f"({disalin} baru disalin)."
    )
    return tujuan_daily


def unduh_dari_kaggle(tujuan_raw: Path) -> Path:
    """Mengunduh arsip dataset dari Kaggle menggunakan Kaggle CLI."""
    tujuan_raw = Path(tujuan_raw)
    tujuan_raw.mkdir(parents=True, exist_ok=True)

    kaggle_exe = shutil.which("kaggle")
    if kaggle_exe is None:
        raise RuntimeError(
            "Kaggle CLI belum terpasang. Pasang dengan `pip install kaggle`, "
            "simpan token di ~/.kaggle/kaggle.json, atau gunakan opsi --dari-lokal."
        )

    cmd = [
        kaggle_exe,
        "datasets",
        "download",
        "-d",
        KAGGLE_DATASET,
        "-p",
        str(tujuan_raw),
        "--unzip",
    ]
    print(f"Menjalankan: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)

    tujuan_daily = tujuan_raw / "daily"
    if not tujuan_daily.exists():
        raise FileNotFoundError(
            f"Unduhan selesai, tetapi folder {tujuan_daily} tidak ditemukan."
        )
    print(f"Dataset berhasil diunduh ke {tujuan_daily}")
    return tujuan_daily


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unduh atau salin dataset mentah Saham Indonesia (BEI / IHSG)."
    )
    parser.add_argument(
        "--dari-lokal",
        type=Path,
        default=None,
        help="Path folder daily/ lokal (misal ../tugas1-abd-2026/data/raw/daily)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help="Folder tujuan data mentah (default: data/raw)",
    )
    args = parser.parse_args(argv)

    try:
        if args.dari_lokal is not None:
            salin_dari_lokal(args.dari_lokal, args.output_dir)
        else:
            unduh_dari_kaggle(args.output_dir)
    except Exception as exc:
        print(f"Gagal menyiapkan dataset: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
