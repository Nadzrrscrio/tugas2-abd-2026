# Tutorial Deploy dan CI/CD — Tugas 2

Tutorial ini membawa repo tim dari laptop sampai dashboard **live** di internet, dengan alur kerja yang menjaga agar hanya kode yang lolos test yang tampil ke publik.

```text
 laptop anggota          GitHub (fork tim)                                  Internet
┌──────────────┐  push  ┌─────────────────────┐  merge  ┌──────┐  deploy  ┌──────────────────────────┐
│ branch fitur │ ─────▶ │ Pull Request         │ ──────▶ │ main │ ───────▶ │ Streamlit Community Cloud│
└──────────────┘        │ ✓ CI: lint + test    │         └──────┘ otomatis │ https://nama.streamlit.app│
                        │ ✓ review 1 anggota   │                           └────────────┬─────────────┘
                        └─────────────────────┘                                        │ hf://
                                                         ┌─────────────────────────────▼──┐
                                                         │ HuggingFace Datasets (Parquet) │
                                                         └────────────────────────────────┘
```

| Platform | Fungsi | Biaya |
|---|---|---|
| **GitHub** | Kode, pull request, CI (GitHub Actions) | Gratis (repo publik) |
| **HuggingFace Datasets** | Menyimpan Parquet hasil olahan yang terlalu besar untuk GitHub | Gratis |
| **Streamlit Community Cloud** | Menjalankan dashboard secara publik | Gratis, tanpa kartu kredit |

> **Mengapa bukan HuggingFace Spaces?** Sejak 2026, Space dengan SDK Docker di akun gratis mensyaratkan langganan PRO ($9/bulan). HuggingFace Datasets tetap gratis, jadi hanya hosting aplikasinya yang pindah.

**Siapa mengerjakan apa:**

| Langkah | Dikerjakan oleh |
|---|---|
| 1. Sinkronkan fork dengan template | Repo & Deploy Maintainer |
| 2. Unggah dataset ke HuggingFace | Data Backend |
| 3. Aktifkan CI dan branch protection | Repo & Deploy Maintainer |
| 4. Alur kerja branch dan pull request | **Semua anggota** |
| 5. Deploy ke Streamlit Community Cloud | Repo & Deploy Maintainer |
| 6. Menjalankan dengan Docker (lokal) | Repo & Deploy Maintainer |
| 7. Rilis `v1.0` | Repo & Deploy Maintainer |
| 8. Jaga dashboard tetap aktif (cron) | Repo & Deploy Maintainer |
| 9. Pipeline data terjadwal, opsional | Data Backend + Maintainer |

> **Penting:** Maintainer sebaiknya **pemilik fork**. Di repo milik akun pribadi, hanya pemilik yang bisa membuka *Settings* (branch protection, Actions). Jika fork tim dibuat oleh anggota lain, pemilik fork itulah yang menjadi Maintainer, atau pindahkan kepemilikan lewat *Settings → General → Transfer ownership*.

---

## Langkah 1 — Sinkronkan fork dengan template terbaru

Template `UMM-GURU/tugas2-abd-2026` diperbarui (deploy ke Streamlit Community Cloud, folder `tests/`, rubrik peran). Fork tim tidak ikut berubah otomatis.

**Cara A, dari GitHub:** buka fork tim, klik **Sync fork → Update branch**.

**Cara B, dari terminal** (jika muncul konflik, misalnya karena `README.md` atau `app.py` sudah diubah tim):

```bash
git remote add upstream https://github.com/UMM-GURU/tugas2-abd-2026.git   # sekali saja
git fetch upstream
git merge upstream/main
# Jika konflik: buka file yang ditandai, pertahankan isi milik tim,
# tambahkan bagian baru dari template, lalu:
git add .
git commit -m "Sinkronkan dengan template terbaru"
git push origin main
```

Setelah sinkron, setiap anggota menjalankan `git pull` di laptop masing-masing.

---

## Langkah 2 — Unggah dataset olahan ke HuggingFace Datasets

GitHub menolak file > 100 MB, dan Streamlit Community Cloud hanya menyediakan memori sekitar 1 GB. Karena itu yang diunggah adalah **Parquet hasil olahan** (sudah dibersihkan, diberi tipe yang benar, dan sebaiknya sudah diagregasi), bukan CSV mentah.

### 2a. Siapkan akun dan token

1. Buat akun di [huggingface.co](https://huggingface.co).
2. Buka **Settings → Access Tokens → Create new token**, pilih tipe **Write**. Salin tokennya.
3. Login dari terminal (token **jangan** ditulis di kode atau di-commit):

```bash
pip install -U huggingface_hub
hf auth login          # tempel token saat diminta
```

### 2b. Unggah folder Parquet

```bash
# Membuat dataset (publik) jika belum ada, lalu mengunggah isi data/processed/ ke akar dataset (.)
hf upload USERNAME_HF/nama-dataset data/processed . --repo-type dataset
```

Ganti `USERNAME_HF/nama-dataset`. Perintah yang sama dipakai lagi setiap kali data diperbarui. Cantumkan tautan dataset di `README.md` dan `data/README.md`.

### 2c. Baca langsung dari dashboard

DuckDB membaca dataset publik di HuggingFace tanpa token dan tanpa mengunduh manual:

```python
import duckdb

URL = "hf://datasets/USERNAME_HF/nama-dataset/transaksi.parquet"
con = duckdb.connect()
con.execute(f"CREATE VIEW transaksi AS SELECT * FROM read_parquet('{URL}')")
```

Untuk folder berisi banyak file, pakai pola `hf://datasets/USERNAME_HF/nama-dataset/*.parquet`.

Di Streamlit, bungkus pembuatan koneksi dengan `@st.cache_resource` agar dibuat sekali saja, dan bungkus kueri dengan `@st.cache_data` (pola Pertemuan 10). Jika tabel hasil olahan kecil (ribuan baris), salin sekali ke memori dengan `CREATE TABLE ... AS SELECT` supaya filter berikutnya tidak mengunduh ulang dari HuggingFace.

> **Dataset privat?** Tambahkan `HF_TOKEN` di Secrets Streamlit (Langkah 5d) dan buat secret DuckDB: `con.execute("CREATE SECRET (TYPE huggingface, TOKEN ?)", [st.secrets["HF_TOKEN"]])`. Dataset publik lebih sederhana dan cukup untuk tugas ini.

---

## Langkah 3 — Aktifkan CI dan branch protection (Maintainer)

### 3a. Aktifkan GitHub Actions di fork

Di fork, GitHub Actions **nonaktif secara default**. Buka tab **Actions**, lalu klik **I understand my workflows, go ahead and enable them**.

Workflow `.github/workflows/lint_check.yml` (job `validate`) berjalan setiap push dan PR:

| Langkah | Tujuan |
|---|---|
| `pip install -r requirements.txt` | Memastikan semua paket bisa dipasang, sama seperti di Streamlit Community Cloud |
| `python -m compileall src app.py` | Tidak ada *syntax error* |
| `ruff check ...` | Tidak ada nama variabel yang belum didefinisikan atau error fatal lain |
| `python -m pytest -q` | Semua test di `tests/` lolos |
| `test -f docs/architecture.md` | Dokumen arsitektur ada |

Push satu commit apa saja agar workflow berjalan sekali; nama job `validate` baru bisa dipilih di 3b setelah pernah berjalan.

### 3b. Lindungi branch `main`

Buka **Settings → Branches → Add classic branch protection rule** (atau **Add branch ruleset**), *Branch name pattern*: `main`, lalu centang:

- ☑ **Require a pull request before merging**
  - ☑ **Require approvals**: 1
- ☑ **Require status checks to pass before merging**
  - Cari dan tambahkan **`validate`**
  - ☑ **Require branches to be up to date before merging**
- ☑ **Do not allow bypassing the above settings** (berlaku juga untuk pemilik repo)

Klik **Create**. Sejak saat ini, `git push origin main` ditolak dan semua perubahan harus lewat PR yang lolos CI dan di-review (Langkah 4).

> **Mengapa penting?** Streamlit Community Cloud mendeploy **setiap** perubahan di `main` tanpa menunggu CI. Branch protection adalah satu-satunya gerbang yang mencegah kode rusak tampil ke publik.

---

## Langkah 4 — Alur kerja branch dan pull request (semua anggota)

Setelah Maintainer menyelesaikan Langkah 3, `main` terkunci: **tidak ada yang bisa push langsung ke `main`**. Setiap pekerjaan masuk lewat pull request (PR).

```bash
git switch main && git pull                      # mulai dari main terbaru
git switch -c backend/kueri-tren-bulanan         # satu branch per pekerjaan
# ... edit, jalankan, uji ...
git add src/queries.py tests/test_queries.py
git commit -m "Tambah kueri tren bulanan per wilayah"
git push -u origin backend/kueri-tren-bulanan
```

Lalu di GitHub:

1. Klik **Compare & pull request**. Isi judul dan deskripsi singkat: apa yang diubah dan cara mengujinya.
2. Tunggu tanda **✓** dari GitHub Actions. Jika **✗**, klik *Details*, baca baris error pertama, perbaiki, lalu push lagi ke branch yang sama (PR ikut diperbarui).
3. Minta satu anggota lain me-**review** (*Reviewers* di kanan). Reviewer membaca perubahan, lalu **Approve** atau memberi komentar.
4. Setelah ✓ dan disetujui, klik **Merge pull request**, lalu **Delete branch**.

Beberapa kebiasaan yang dinilai:

- **Nama branch** diawali peran: `backend/...`, `frontend/...`, `infra/...`.
- **Pesan commit** menjelaskan isi perubahan ("Tambah filter rentang tanggal"), bukan "update" atau "fix".
- **Commit kecil dan sering**, dicicil per fase, bukan satu commit besar menjelang deadline.
- **Kerjakan di wilayah peran sendiri.** Nilai peran dihitung dari commit akun Anda di file-file peran Anda.

**Menguji sebelum push** (dari akar repo):

```bash
python -m pytest -q                                          # test
ruff check src app.py --select=E9,F63,F7,F82                 # lint, sama dengan CI
streamlit run app.py                                         # coba di http://localhost:8501
```

---

## Langkah 5 — Deploy ke Streamlit Community Cloud (Maintainer)

### 5a. Pastikan repo siap

Streamlit Community Cloud **tidak memakai `Dockerfile`**. Environment dibangun dari file-file berikut di akar repo:

| File | Isi | Wajib? |
|---|---|---|
| `app.py` | Aplikasi Streamlit | Ya |
| `requirements.txt` | Paket Python, satu per baris | Ya |
| `packages.txt` | Paket sistem (`apt-get`), satu per baris | Hanya jika perlu |
| `.streamlit/config.toml` | Tema dan konfigurasi Streamlit | Tidak |

Jika `Dockerfile` tim memasang paket lewat `apt-get`, salin nama paketnya ke `packages.txt`.

### 5b. Hubungkan akun

1. Buka [share.streamlit.io](https://share.streamlit.io), klik **Continue with GitHub**.
2. Izinkan Streamlit mengakses repo GitHub Anda.

### 5c. Buat aplikasi

Klik **Create app → Deploy a public app from GitHub**, lalu isi:

| Isian | Nilai |
|---|---|
| Repository | `USERNAME-PEMILIK/tugas2-abd-2026` |
| Branch | `main` |
| Main file path | `app.py` |
| App URL | nama pendek produk data tim, misalnya `cuaca-ekstrem-id` → `https://cuaca-ekstrem-id.streamlit.app` |

### 5d. Advanced settings

- **Python version: 3.12**, sama dengan CI dan `Dockerfile`. Versi Python tidak bisa diubah setelah deploy (harus hapus lalu deploy ulang).
- **Secrets** (format TOML), hanya jika dibutuhkan:

```toml
HF_TOKEN = "hf_xxx"        # hanya untuk dataset privat
```

Nilai ini dibaca dengan `st.secrets["HF_TOKEN"]`. Rahasia **tidak pernah** ditulis di kode atau di-commit (`.streamlit/secrets.toml` dan `.env` sudah masuk `.gitignore`).

Klik **Deploy**. Build pertama butuh beberapa menit. Pantau log di panel kanan bawah (**Manage app**).

### 5e. Setelah live

- **Deploy otomatis.** Setiap merge ke `main` langsung tampil dalam hitungan detik. Jika `requirements.txt` berubah, environment dibangun ulang (lebih lama).
- **Log dan reboot.** Buka aplikasi, klik **Manage app** di kanan bawah. Dari sana bisa melihat log, **Reboot app**, dan mengubah Secrets.
- **Aplikasi tidur setelah sekitar 12 jam tanpa pengunjung.** Pengunjung akan melihat tombol **"Yes, get this app back up!"**, dan aplikasi bangun dalam kurang dari satu menit. Langkah 8 membuat GitHub Actions mengunjungi dashboard secara berkala agar tidak tidur. Tetap buka dashboard beberapa menit sebelum merekam video.
- **Batas sumber daya** sekitar 1 GB memori, sama untuk semua pengguna. Jika muncul *"This app has gone over its resource limits"*, kurangi data yang dimuat ke memori (lihat Langkah 2c).
- **Uji dari HP**, bukan hanya dari laptop sendiri, lalu tulis URL-nya di `README.md`.

---

## Langkah 6 — Menjalankan dengan Docker secara lokal (Maintainer)

`Dockerfile` tidak dipakai untuk deploy, tetapi dinilai sebagai bukti bahwa aplikasi bisa dijalankan di komputer mana pun:

```bash
docker build -t dashboard-tugas2 .
docker run --rm -p 8501:8501 dashboard-tugas2
```

Buka http://localhost:8501. Jika aplikasi membaca data dari `hf://`, container langsung menampilkan data yang sama dengan versi live.

---

## Langkah 7 — Rilis `v1.0` (Maintainer)

Saat versi final sudah di `main` dan live:

1. Buka **Releases → Draft a new release**.
2. **Choose a tag**: ketik `v1.0`, pilih *Create new tag on publish*, target `main`.
3. Isi judul, ringkasan fitur, tautan dashboard live, dan tautan video demo.
4. Klik **Publish release**.

Commit yang ditandai `v1.0` adalah versi yang dinilai.

---

## Langkah 8 — Jaga dashboard tetap aktif dengan cron (Maintainer)

Streamlit Community Cloud menidurkan aplikasi setelah sekitar 12 jam tanpa pengunjung. Dosen atau pengguna yang membuka dashboard saat tidur harus menunggu aplikasi dibangunkan. Template sudah menyediakan workflow yang **mengunjungi dashboard setiap 6 jam** dengan browser headless:

| File | Fungsi |
|---|---|
| `.github/workflows/jaga_app_aktif.yml` | Jadwal `cron` setiap 6 jam + tombol jalankan manual |
| `.github/scripts/bangunkan_app.py` | Membuka dashboard dengan Playwright (Chromium), mengklik **"Yes, get this app back up!"** jika aplikasi tidur, dan menunggu sampai antarmuka Streamlit tampil |

**Mengapa tidak cukup `curl` setiap 12 jam?**

- Permintaan HTTP biasa (`curl`, `wget`) hanya mengambil halaman pembungkus. Aplikasi Streamlit baru berjalan saat **browser** membuka koneksi WebSocket, jadi kunjungan `curl` tidak dihitung dan tidak bisa mengklik tombol bangun.
- Jadwal GitHub Actions bisa **terlambat** beberapa menit sampai beberapa puluh menit. Jadwal tepat 12 jam berisiko kalah cepat dari batas tidur, sehingga dipakai setiap 6 jam.

### 8a. Isi URL dashboard

Di repo GitHub: **Settings → Secrets and variables → Actions → Variables → New repository variable**.

| Nama | Nilai |
|---|---|
| `STREAMLIT_URL` | `https://nama-app.streamlit.app` (sama dengan tautan di README) |

URL bukan rahasia, jadi disimpan di *Variables*, bukan *Secrets*. Selama variabel ini kosong, workflow dilewati (tidak gagal).

### 8b. Isi workflow

```yaml
on:
  schedule:
    - cron: "17 */6 * * *"      # menit 17 setiap 6 jam (UTC) ≈ 07:17, 13:17, 19:17, 01:17 WIB
  workflow_dispatch:

jobs:
  kunjungi:
    if: vars.STREAMLIT_URL != ''
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: |
          pip install playwright==1.65.3
          python -m playwright install --with-deps chromium
      - run: python .github/scripts/bangunkan_app.py
        env:
          STREAMLIT_URL: ${{ vars.STREAMLIT_URL }}
```

Menit `17` sengaja bukan `0`, karena awal jam adalah waktu tersibuk GitHub Actions dan jadwal di menit 0 paling sering terlambat. Format `cron`: `menit jam tanggal bulan hari-dalam-minggu`, selalu dalam **UTC** (WIB = UTC+7); periksa ekspresinya di [crontab.guru](https://crontab.guru).

### 8c. Aktifkan dan uji

1. Pastikan GitHub Actions sudah aktif di fork (Langkah 3a).
2. Buka tab **Actions → Jaga Dashboard Tetap Aktif**. Di fork, workflow terjadwal bisa nonaktif: klik **Enable workflow** jika tombol itu muncul.
3. Klik **Run workflow**. Log yang benar berisi `Aplikasi tampil setelah ... detik.`
4. Jika run gagal (merah), GitHub mengirim email ke Maintainer. Buka log run:

| Pesan di log | Arti | Solusi |
|---|---|---|
| `URL salah, aplikasi dihapus, atau aplikasi privat` | `STREAMLIT_URL` salah atau aplikasi tidak publik | Salin ulang URL dari Streamlit; pastikan aplikasi publik |
| `Aplikasi tidak tampil dalam 180 detik` | Aplikasi error saat start (mis. paket hilang, memori habis) | Lihat log di **Manage app**; tangkapan layar ada di *Artifacts* run tersebut |

### 8d. Batasan yang perlu diketahui

- Jadwal hanya berjalan dari workflow di branch `main`.
- GitHub **menonaktifkan** workflow terjadwal di repo publik yang tidak ada aktivitas commit selama 60 hari. Setelah tugas selesai, aplikasi akan kembali tidur jika repo tidak disentuh.
- Workflow ini hanya mencegah tidur. Jika aplikasi crash atau melewati batas memori, kunjungan berkala tidak memperbaikinya; periksa log di **Manage app**.

---

## Langkah 9 — Pipeline data terjadwal (opsional)

Jika sumber data tim terus bertambah (data harian BMKG, harga pasar, ulasan baru), pipeline bisa dijalankan otomatis setiap hari oleh **GitHub Actions**. Polanya sama dengan Pertemuan 11 (`notebooks/P11_pipeline/proyek/`):

```text
cron 08:00 WIB ─▶ GitHub Actions: unduh data ─▶ pipeline ─▶ test ─▶ hf upload ─▶ HF Datasets
                                                                                   │ hf://
                                                          Streamlit Community Cloud┘ (cache kedaluwarsa → data baru tampil)
```

Dashboard **tidak perlu dideploy ulang**: aplikasi membaca Parquet langsung dari HF Datasets, jadi data baru tampil begitu cache Streamlit kedaluwarsa.

### 9a. Pastikan pipeline bisa jalan dari nol dengan satu perintah

Mesin GitHub Actions **selalu kosong**: tidak ada folder `data/`, tidak ada file di laptop siapa pun. Uji dulu di laptop dari clone yang bersih:

```bash
python scripts/unduh_data.py      # unduh data mentah (sesuaikan nama skrip tim)
python src/pipeline.py            # bersihkan & simpan Parquet ke data/processed/
ls data/processed                 # harus berisi file Parquet
```

Pipeline sebaiknya **idempoten** (dijalankan dua kali hasilnya sama, tidak menumpuk duplikat) dan **gagal dengan jelas** (keluar dengan kode ≠ 0 jika data rusak), seperti `pipeline.py` di Pertemuan 11.

### 9b. Simpan token dan nama dataset di GitHub

Di repo GitHub: **Settings → Secrets and variables → Actions**.

| Tab | Nama | Nilai |
|---|---|---|
| Secrets | `HF_TOKEN` | Token HuggingFace tipe **Write** (Langkah 2a) |
| Variables | `HF_DATASET` | `USERNAME_HF/nama-dataset` |

Token adalah rahasia (disamarkan di log). Nama dataset bukan rahasia, jadi disimpan di *Variables*.

### 9c. Tambahkan workflow `.github/workflows/pipeline_harian.yml`

```yaml
name: Pipeline Harian

on:
  schedule:
    - cron: "0 1 * * *"        # setiap hari 01:00 UTC = 08:00 WIB
  workflow_dispatch:            # tombol "Run workflow" untuk menjalankan manual

jobs:
  perbarui-data:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt pytest huggingface_hub
      - name: Test dulu; jika gagal, data lama di HF Datasets tidak ditimpa
        run: python -m pytest -q
      - name: Jalankan pipeline dari nol
        run: python scripts/unduh_data.py && python src/pipeline.py
      - name: Unggah Parquet olahan ke HuggingFace Datasets
        env:
          HF_TOKEN: ${{ secrets.HF_TOKEN }}
        run: hf upload "${{ vars.HF_DATASET }}" data/processed . --repo-type dataset --commit-message "Pembaruan data otomatis"
```

Workflow ini masuk lewat pull request seperti perubahan lain (Langkah 4).

### 9d. Membaca jadwal `cron`

Lima kolom: `menit jam tanggal bulan hari-dalam-minggu`, selalu dalam **UTC** (WIB = UTC+7).

| Jadwal | `cron` |
|---|---|
| Setiap hari 08:00 WIB | `0 1 * * *` |
| Setiap 6 jam | `0 */6 * * *` |
| Setiap Senin 07:00 WIB | `0 0 * * 1` |
| Tanggal 1 setiap bulan 07:00 WIB | `0 0 1 * *` |

Gunakan [crontab.guru](https://crontab.guru) untuk memeriksa ekspresi.

### 9e. Uji dan pantau

1. Tab **Actions → Pipeline Harian → Run workflow** untuk menjalankan sekali secara manual.
2. Buka log run: pastikan langkah test, pipeline, dan unggah berwarna hijau, lalu cek tab *Files* di halaman dataset HuggingFace (ada commit "Pembaruan data otomatis").
3. Di dashboard, pastikan fungsi yang membaca data punya cache yang kedaluwarsa, misalnya `@st.cache_data(ttl="1h")`, agar data baru terbaca tanpa reboot.

### Yang perlu diketahui tentang `schedule`

- Jadwal hanya berjalan dari workflow di **branch default** (`main`).
- Di fork, workflow terjadwal bisa nonaktif. Buka tab **Actions**, pilih *Pipeline Harian*, dan klik **Enable workflow** jika muncul tombolnya.
- Jadwal bisa **terlambat** beberapa menit sampai beberapa puluh menit saat GitHub sibuk; jangan bergantung pada menit yang tepat.
- GitHub **menonaktifkan** workflow terjadwal di repo publik yang tidak ada aktivitas commit selama 60 hari.
- Satu job dibatasi 6 jam dan sekitar 14 GB disk. Jika data mentah lebih besar, proses per bagian (per tanggal/partisi) atau unduh hanya data baru (inkremental).

---

## Troubleshooting

| Gejala | Penyebab umum | Solusi |
|---|---|---|
| Tab Actions kosong, CI tidak jalan | Actions di fork belum diaktifkan | Langkah 3a |
| `validate` tidak muncul di daftar status check | Workflow belum pernah berjalan | Push satu commit, tunggu selesai, ulangi 3b |
| `git push origin main` ditolak | Branch protection aktif (memang seharusnya) | Buat branch dan PR (Langkah 4) |
| CI ✗ di `pytest` | Test gagal atau kueri berubah | Jalankan `python -m pytest -q` di laptop, baca pesan `assert` pertama |
| Log Streamlit: `ModuleNotFoundError` | Paket belum ada di `requirements.txt` | Tambahkan paketnya, push lewat PR |
| *This app has gone over its resource limits* | Data terlalu besar dimuat ke memori | Agregasi di pipeline, baca hanya kolom/baris yang perlu, pakai `@st.cache_data` |
| `HTTP 401/404` saat membaca `hf://` | Dataset privat, salah nama, atau salah path file | Periksa URL di halaman dataset; jadikan publik atau isi `HF_TOKEN` |
| Perubahan di `main` tidak tampil | Aplikasi diarahkan ke branch lain, atau build gagal | Periksa *Settings* aplikasi dan log di **Manage app**, lalu **Reboot app** |
| Dashboard tetap tidur walau ada workflow jaga | `STREAMLIT_URL` kosong, workflow belum di-enable, atau run gagal | Langkah 8c |
| Workflow terjadwal tidak pernah berjalan | Workflow belum di `main`, belum di-enable di fork, atau repo tidak aktif 60 hari | Langkah 9e dan bagian *Yang perlu diketahui tentang schedule* |
| `hf upload` gagal 401/403 di Actions | `HF_TOKEN` belum diisi atau bukan tipe Write | Langkah 9b |
| Jalan di laptop, gagal di cloud | Path absolut, file data tidak ada di repo, beda versi Python | Pakai path relatif atau `hf://`, samakan Python 3.12 |
