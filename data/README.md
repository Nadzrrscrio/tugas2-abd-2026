# Panduan Dataset — Tugas 2 (Data Product)

Folder ini digunakan untuk menempatkan dataset yang dipakai dalam dashboard analitik.

> **PENTING:** Jangan pernah melakukan `git commit` atau `git push` file dataset besar (>100MB) langsung ke repository GitHub! File data besar harus diabaikan melalui `.gitignore`.

---

> **Data teks:** boleh jika setiap baris memiliki kolom waktu dan kategori/wilayah. Hasil NLP disimpan sebagai kolom baru dalam Parquet (lihat README utama, bagian Jenis Data).

## Informasi Dataset Kelompok

- **Nama Dataset:** Dataset Saham Indonesia / Indonesia Stock Dataset (IHSG)
- **Sumber Data:** https://www.kaggle.com/datasets/muamkh/ihsgstockdata
- **Ukuran File Mentah:** ~4,02 GB (keseluruhan arsip Kaggle); sekitar 83,5 MB untuk folder `daily/` (824 file CSV)
- **Jumlah Baris:** 2.469.667 baris (824 emiten, periode 2001-2023)
- **Format File:** CSV (di `data/raw/daily/*.csv`), lalu diolah menjadi Parquet di `data/processed/`

---

## Instruksi Pengunduhan & Penyiapan Data

Tuliskan perintah atau script untuk mengunduh dataset secara otomatis:

```bash
# Unduh dataset mentah dari Kaggle ke folder data/raw/
kaggle datasets download -d muamkh/ihsgstockdata -p data/raw --unzip

# Jalankan pipeline untuk membersihkan dan menggabungkan CSV harian ke Parquet
python src/pipeline.py
```

---

## Skema Struktur Kolom Data

| Nama Kolom | Tipe Data | Deskripsi Makna Bisnis |
|------------|:---------:|------------------------|
| `timestamp` | Date | Tanggal transaksi perdagangan saham (`YYYY-MM-DD`) |
| `ticker` | Utf8 | Kode emiten saham di BEI yang diambil dari nama file CSV (misal `BBCA`, `BBRI`, `TLKM`) |
| `open` | Float64 | Harga pembukaan saham pada hari perdagangan (IDR) |
| `low` | Float64 | Harga terendah saham pada hari perdagangan (IDR) |
| `high` | Float64 | Harga tertinggi saham pada hari perdagangan (IDR) |
| `close` | Float64 | Harga penutupan saham pada hari perdagangan (IDR) |
| `volume` | Float64 | Jumlah lembar saham yang diperdagangkan pada hari tersebut |
