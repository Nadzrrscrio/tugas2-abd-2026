"""Contoh test untuk src/queries.py (tanggung jawab peran Data Backend).

Jalankan dari akar repo:
    python -m pytest -q

Test memakai tabel kecil buatan sendiri, bukan dataset asli, sehingga bisa berjalan di GitHub Actions
tanpa mengunduh data. Ganti dan tambah test ini sesuai kueri tim Anda.
"""

import duckdb
import pytest

from src import queries as q


@pytest.fixture
def con():
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE transaksi AS
        SELECT 'Wilayah ' || (range % 3)                          AS wilayah,
               DATE '2026-01-01' + INTERVAL (range % 10) DAYS     AS tanggal,
               range * 1.0                                        AS nilai_metrik,
               CASE WHEN range % 4 = 0 THEN 'A' ELSE 'B' END      AS kategori
        FROM range(100)
    """)
    return con


def test_ringkasan_wilayah_satu_baris_per_wilayah(con):
    hasil = q.query_ringkasan_wilayah(con)
    assert hasil.height == 3
    assert hasil["total_transaksi"].sum() == 100


def test_agregasi_temporal_harian_terurut(con):
    hasil = q.query_agregasi_temporal(con, interval="1 DAY")
    assert hasil.height == 10
    assert hasil["periode_waktu"].is_sorted()


def test_distribusi_kategori_total_100_persen(con):
    hasil = q.query_distribusi_kategori(con)
    assert hasil["persentase_kontribusi"].sum() == pytest.approx(100.0)
