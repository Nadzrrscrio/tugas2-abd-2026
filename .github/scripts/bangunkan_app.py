"""Membuka dashboard Streamlit Community Cloud seperti pengunjung sungguhan.

Dijalankan terjadwal oleh .github/workflows/jaga_app_aktif.yml agar aplikasi tidak tidur
(Streamlit Community Cloud menidurkan aplikasi setelah sekitar 12 jam tanpa pengunjung).

- Jika aplikasi sedang tidur, tombol "Yes, get this app back up!" diklik.
- Skrip menunggu sampai antarmuka Streamlit benar-benar tampil. Permintaan HTTP biasa
  (curl) tidak dihitung sebagai kunjungan, karena aplikasi baru berjalan saat browser
  membuka koneksi WebSocket; karena itu dipakai browser headless (Playwright).
- Keluar dengan kode 1 jika aplikasi gagal tampil, sehingga run di tab Actions berwarna
  merah dan Maintainer mendapat email notifikasi.

Uji lokal:
    pip install playwright && python -m playwright install chromium
    STREAMLIT_URL=https://nama-app.streamlit.app python .github/scripts/bangunkan_app.py
"""

import os
import sys
import time

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

URL = os.environ.get("STREAMLIT_URL", "").strip()
BATAS_DETIK = 180  # bangun dari tidur bisa butuh 1-2 menit


def aplikasi_tampil(page) -> bool:
    """Antarmuka Streamlit tampil di halaman utama atau di dalam iframe aplikasi."""
    return any(
        not frame.is_detached() and frame.locator('[data-testid="stAppViewContainer"]').count() > 0
        for frame in page.frames
    )


def main() -> int:
    if not URL:
        print("Variabel STREAMLIT_URL belum diisi (Settings → Secrets and variables → Actions → Variables). Dilewati.")
        return 0

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        print(f"Membuka {URL}")
        page.goto(URL, wait_until="domcontentloaded", timeout=60_000)

        tombol = page.get_by_role("button", name="Yes, get this app back up!")
        try:
            tombol.wait_for(state="visible", timeout=15_000)
            print("Aplikasi sedang tidur. Membangunkan ...")
            tombol.click()
        except PlaywrightTimeout:
            print("Aplikasi tidak sedang tidur.")

        mulai = time.time()
        while time.time() - mulai < BATAS_DETIK:
            if page.get_by_text("do not have access to this app or it does not exist").count() > 0:
                print("URL salah, aplikasi dihapus, atau aplikasi privat. Pastikan aplikasi publik dan URL di variabel STREAMLIT_URL benar.")
                browser.close()
                return 1
            if aplikasi_tampil(page):
                print(f"Aplikasi tampil setelah {time.time() - mulai:.0f} detik.")
                page.wait_for_timeout(10_000)  # biarkan sesi aktif sebentar agar tercatat sebagai kunjungan
                browser.close()
                return 0
            page.wait_for_timeout(5_000)

        page.screenshot(path="gagal_bangun.png", full_page=True)
        print(f"Aplikasi tidak tampil dalam {BATAS_DETIK} detik. Periksa log di Manage app.")
        browser.close()
        return 1


if __name__ == "__main__":
    sys.exit(main())
