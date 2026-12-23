# Dockerfile untuk menjalankan dashboard secara LOKAL dan membuktikan reprodusibilitas.
# Deploy publik memakai Streamlit Community Cloud, yang TIDAK membaca file ini
# (lihat docs/tutorial_deploy.md). Jika menambah paket sistem lewat apt-get di sini,
# tambahkan juga ke packages.txt agar tersedia di Streamlit Community Cloud.
FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8501

HEALTHCHECK CMD curl --fail http://localhost:8501/_stcore/health || exit 1

ENTRYPOINT ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
