# Dokumen Arsitektur & Pitch Proposal Produk Data (Phase 1)

**Mata Kuliah:** Analisis Big Data  
**Target Check-in:** Pertemuan 10 (Diumumkan Pertemuan 8, repositori dibagikan Pertemuan 9)  
**Nama Tim:** Berani Mandiri (Individu)  
**Topik / Judul Produk Data:** Dashboard Analitik Pasar Saham Indonesia (BEI / IHSG 2001-2023)  

---

## 1. Problem Statement & Sasaran Pengguna (The Pitch)

### 1.1 Latar Belakang Masalah
Pada Tugas 1 sebelumnya, saya sudah menganalisis data historis saham Bursa Efek Indonesia (BEI) yang terdiri dari 824 emiten dengan total 2.469.667 baris data harian dari tahun 2001 sampai 2023. Hasil analisis di Tugas 1 masih berupa notebook statis, jadi kalau ingin mengecek kode saham tertentu, membandingkan periode waktu berbeda (seperti saat krisis 2008 atau pandemi 2020), atau melihat perbandingan risiko dan return antar emiten, kodenya harus diubah dan dijalankan ulang satu per satu. Karena ukuran datanya lebih dari 2,4 juta baris, pengolahan langsung dengan spreadsheet atau Pandas biasa juga cukup berat di memori. Dari situ, saya membuat dashboard web interaktif berbasis DuckDB, Polars, dan Streamlit agar data saham BEI bisa dieksplorasi langsung lewat filter tanpa harus menjalankan notebook lagi.

### 1.2 Target Pengguna (Target Audience)
Pengguna utama dashboard ini adalah mahasiswa (informatika maupun ekonomi), investor ritel pemula, dan siapa saja yang ingin melihat riwayat pergerakan harga saham Indonesia, likuiditas perdagangan, serta perbandingan risiko dan keuntungan antar emiten secara cepat.

### 1.3 Nilai Tambah & Wawasan Utama
Lewat dashboard ini, pengguna bisa langsung melihat tren harga penutupan dan moving average pada rentang tahun yang dipilih, membandingkan saham mana yang lebih stabil dan mana yang lebih fluktuatif, serta melihat daftar saham dengan volume transaksi terbesar. Selain itu, pengguna juga bisa mengecek pola return harian (Senin sampai Jumat), hasil pengelompokan profil saham (clustering), prediksi volatilitas beserta metrik evaluasinya, dan mengunduh ringkasan data hasil filter dalam format CSV.

---

## 2. Sumber Dataset & Skala Data

| Parameter | Keterangan |
|-----------|------------|
| **Nama Dataset** | Dataset Saham Indonesia / Indonesia Stock Dataset (IHSG) |
| **Sumber Resmi** | https://www.kaggle.com/datasets/muamkh/ihsgstockdata |
| **Format Awal** | Multi-file CSV (824 file CSV per emiten di folder `daily/`) |
| **Ukuran Data** | ~4,02 GB untuk keseluruhan arsip Kaggle; folder `daily/` sekitar 83,5 MB dengan total 2.469.667 baris |
| **Dimensi Waktu / Temporal** | 16 April 2001 sampai 6 Januari 2023, pencatatan harian (per hari perdagangan) |
| **Fitur / Kolom Kunci** | `timestamp`, `ticker`, `open`, `low`, `high`, `close`, `volume`, serta kolom turunan `daily_return_pct`, `nilai_transaksi`, `ma_7`, `ma_30`, dan `is_outlier` |

---

## 3. Diagram Arsitektur Data & Aliran Informasi

Gambarkan alur bagaimana data mengalir dari disk mentah hingga ke antarmuka pengguna:

```mermaid
flowchart TD
    A[824 File CSV Saham BEI >2,4 Juta Baris] --> B[DuckDB In-Process Analytics Engine]
    B -->|Filter & Agregasi Cepat| C[Polars LazyFrame Transformation]
    C -->|Hasil Ringkas Terstruktur| D[Streamlit Caching Layer @st.cache_data & @st.cache_resource]
    D --> E[Interactive UI Controls: Sidebar Widgets & Date Pickers]
    E --> F[Plotly Express / Graph Objects Charts]
    F --> G[Streamlit Community Cloud Live Web App]
    H[HuggingFace Datasets: Parquet hasil olahan & evaluasi model] -.->|read_parquet hf://| B
```

---

## 4. Rencana Pemrosesan Data & Strategi Caching

### 4.1 Peran DuckDB (SQL Engine)
- Data akan disimpan dalam format Parquet (terkompresi ZSTD dan diurutkan berdasarkan tanggal dan kode saham) di HuggingFace Datasets, lalu dibaca langsung oleh DuckDB menggunakan `read_parquet('hf://datasets/...')`. Untuk pengujian lokal, path diarahkan ke folder `data/processed/`.
- Pekerjaan berat yang ditangani DuckDB antara lain query filter dinamis memakai parameter (`?`) untuk pilihan emiten dan rentang tanggal, perhitungan angka KPI dan selisih periode sebelumnya, agregasi waktu (`date_trunc` harian, mingguan, dan bulanan), peringkat Top-N saham paling likuid, korelasi antar kolom harga/volume, serta pengambilan sampel tabel dengan `LIMIT 1000`.

### 4.2 Peran Polars (Transformasi Data)
- Di tahap pipeline offline (`src/pipeline.py`), Polars dengan `pl.scan_csv()` (LazyFrame) dipakai untuk membaca dan membersihkan 824 file CSV tanpa membebani RAM. Prosesnya meliputi pengambilan `ticker` dari nama file, konversi `timestamp` ke tipe Date, penghapusan duplikat berdasarkan `['ticker', 'timestamp']`, penyaringan harga tidak valid (`close <= 0`), serta pembuatan kolom `daily_return_pct` dan `nilai_transaksi`. Di tahap offline ini juga dijalankan pemodelan lanjutan (prediksi volatilitas harian dengan pembagian data latih/uji berbasis waktu serta evaluasi RMSE/MAE/$R^2$, dan clustering profil risiko-return emiten dengan K-Means) lalu hasilnya disimpan ke file Parquet terpisah.
- Di sisi backend dashboard, Polars dipakai untuk mengolah data ringkas dari DuckDB seperti menghitung moving average (`rolling_mean`), rata-rata return per hari perdagangan (Senin-Jumat), dan penandaan outlier return menggunakan metode IQR.

### 4.3 Strategi Optimasi Memori & Caching Streamlit
- Koneksi DuckDB disimpan memakai `@st.cache_resource` supaya dibuat sekali saja selama aplikasi berjalan (dengan `con.cursor()` di tiap query agar aman saat diakses bersamaan). Fungsi query yang bergantung pada filter pengguna dibungkus `@st.cache_data` (dengan batas `ttl` dan `max_entries`) supaya ketika filter yang sama dipilih ulang, hasilnya langsung muncul tanpa query ulang.
- Karena batas RAM Streamlit Community Cloud gratis sekitar 1 GB, data mentah 2,46 juta baris tidak akan dimuat utuh ke memori Streamlit maupun disimpan di `st.session_state`. Semua proses pembersihan, agregasi besar, dan pelatihan model dikerjakan dulu secara offline menjadi Parquet di HuggingFace Datasets, sehingga aplikasi hanya menerima hasil agregasi yang ukurannya kecil.

---

## 5. Rencana Tampilan Dashboard (Wireframe & Fitur UI)

1. **Header & Key Metrics KPI:**
   - 4 kartu metrik (`st.metric`): Total Data Terfilter, Jumlah Emiten Aktif, Rata-rata Harga Penutupan / Return Harian, dan Total Volume Perdagangan.
2. **Filter Interaktif (Sidebar):**
   - Pilihan kode saham (`ticker` multiselect beserta preset saham bluechip), pilihan rentang tanggal (2001-2023), pilihan rentang waktu tren (Harian, Mingguan, Bulanan), jendela moving average, serta filter klaster profil risiko. Jika hasil filter kosong, aplikasi menampilkan pesan peringatan dan tidak error.
3. **Panel Visualisasi Utama:**
   - **Tab 1 — Tren Temporal:** Grafik garis harga penutupan dengan moving average yang dilengkapi range slider, serta grafik batang volume perdagangan.
   - **Tab 2 — Analisis Distribusi & Anomali:** Box plot perbandingan distribusi harga/return antar emiten terpilih beserta penandaan anomali IQR, dan scatter plot Risiko (volatilitas) vs Return harian berdasarkan klaster emiten.
   - **Tab 3 — Likuiditas, Siklus & Evaluasi Model:** Grafik batang horizontal Top-N emiten dengan volume terbesar, grafik rata-rata return per hari perdagangan (Senin-Jumat), heatmap korelasi OHLCV, serta grafik hasil evaluasi model prediksi volatilitas (aktual vs prediksi dan feature importance).
   - **Tab 4 — Tabel Data Detail:** Cuplikan data hasil filter (dibatasi `LIMIT` dari DuckDB) beserta tombol unduh ringkasan dalam format CSV.

---

## 6. Pembagian Tugas & Tanggung Jawab Anggota Tim

Setiap anggota memegang satu peran, dan nilai perorangan dihitung dari rubrik peran tersebut (lihat bagian **Penilaian** di `README.md`).

| Anggota Tim | Peran | Tanggung Jawab Utama di Phase 1 - 4 |
|-------------|-------|-------------------------------------|
| Nadzar Secario Djaku | Data Backend | Pembersihan 824 CSV ke Parquet di HuggingFace Datasets, pemodelan dan evaluasi offline, pembuatan `src/queries.py`, pengisian `data/README.md`, dan unit test di `tests/test_queries.py` |
| Nadzar Secario Djaku | Aplikasi Frontend | Pembangunan `app.py`: minimal 3 filter sidebar, 4 kartu KPI, minimal 6 grafik Plotly (minimal 3 jenis), minimal 5 narasi insight di dashboard, serta penerapan caching |
| Nadzar Secario Djaku | Repo & Deploy Maintainer | Pengaturan branch protection dan alur PR, GitHub Actions CI (`ruff` dan `pytest`) beserta cron keep-alive, pengujian `Dockerfile` lokal, deploy ke Streamlit Community Cloud, laporan `README.md`, rilis `v1.0`, dan video presentasi 3-4 menit |

