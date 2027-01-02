FROM python:3.11-slim

ENV APP_HOST=0.0.0.0 PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# System dependencies: FFmpeg + Noto Bengali fonts for Bangla subtitles
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    g++ \
    espeak-ng \
    poppler-utils ffmpeg \
    fonts-noto-core \
    tzdata \
    util-linux \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

RUN mkdir -p /app/logs /app/database /app/output /app/assets /app/voices /app/credentials

EXPOSE 8501 8008

CMD ["python", "start_hostvra.py"]
