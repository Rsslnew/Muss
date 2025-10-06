# Dockerfile (simple)
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TZ=Asia/Jakarta

# Opsional tapi umum: ffmpeg + opus untuk py-tgcalls/yt-dlp
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libopus0 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Ubah sesuai entry kamu
CMD ["python3", "YukkiMusic"]