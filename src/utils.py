"""Fungsi utilitas pemformatan angka, mata uang, persentase, dan pembacaan Parquet."""

from __future__ import annotations

import math
from typing import Union

import polars as pl

Number = Union[int, float, None]


def _tidak_valid(nilai: Number) -> bool:
    return nilai is None or (isinstance(nilai, float) and (math.isnan(nilai) or math.isinf(nilai)))


def format_rupiah(nilai: Number) -> str:
    """Memformat nilai numerik menjadi mata uang Rupiah Indonesia (contoh: Rp 1.500.000)."""
    if _tidak_valid(nilai):
        return "Rp 0"
    return f"Rp {nilai:,.0f}".replace(",", ".")


def format_rupiah_ringkas(nilai: Number) -> str:
    """Memformat nilai Rupiah besar menjadi bentuk ringkas (rb, jt, M, T)."""
    if _tidak_valid(nilai):
        return "Rp 0"
    abs_nilai = abs(nilai)
    for batas, satuan in [(1e12, "T"), (1e9, "M"), (1e6, "jt"), (1e3, "rb")]:
        if abs_nilai >= batas:
            return f"Rp {nilai / batas:,.2f} {satuan}".replace(",", ".")
    return format_rupiah(nilai)


def format_angka_ringkas(angka: Number) -> str:
    """Memformat angka besar menjadi notasi ringkas (K, M, B, T)."""
    if _tidak_valid(angka):
        return "0"
    abs_angka = abs(angka)
    if abs_angka >= 1_000_000_000_000:
        return f"{angka / 1_000_000_000_000:.2f} T"
    if abs_angka >= 1_000_000_000:
        return f"{angka / 1_000_000_000:.2f} B"
    if abs_angka >= 1_000_000:
        return f"{angka / 1_000_000:.2f} M"
    if abs_angka >= 1_000:
        return f"{angka / 1_000:.1f} K"
    return f"{angka:.2f}"


def format_persen(nilai: Number, show_sign: bool = False) -> str:
    """Memformat angka persen dengan dua digit desimal."""
    if _tidak_valid(nilai):
        return "-"
    return f"{nilai:+.2f}%" if show_sign else f"{nilai:.2f}%"


def hitung_delta_persen(sekarang: Number, sebelum: Number) -> str | None:
    """Menghitung selisih persentase antar dua periode untuk delta pada st.metric."""
    if _tidak_valid(sekarang) or _tidak_valid(sebelum) or sebelum == 0:
        return None
    persen = (sekarang - sebelum) / abs(sebelum) * 100.0
    return f"{persen:+.1f}% vs periode sebelumnya"


def load_parquet_aman(filepath_glob: str) -> pl.DataFrame:
    """Membaca file Parquet menggunakan Polars lazy scan."""
    return pl.scan_parquet(filepath_glob).collect()
