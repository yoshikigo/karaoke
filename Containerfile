# Karaoke (YouTube → karaoke) — FastAPI + Demucs + ffmpeg/rubberband
FROM docker.io/library/python:3.12-slim-bookworm

ARG TORCH_INDEX=https://download.pytorch.org/whl/cu126
ARG TORCH_SPEC="torch==2.7.1 torchaudio==2.7.1"
ARG DENO_VERSION=v2.5.4

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl ca-certificates libsndfile1 tini unzip \
 && rm -rf /var/lib/apt/lists/* \
 && ffmpeg -hide_banner -filters 2>/dev/null | grep -q rubberband \
 || (echo "ffmpeg lacks the rubberband filter" >&2; exit 1)

# yt-dlp needs a JavaScript runtime for YouTube's signature / n-parameter challenges
RUN curl -fsSL -o /tmp/deno.zip \
      "https://github.com/denoland/deno/releases/download/${DENO_VERSION}/deno-x86_64-unknown-linux-gnu.zip" \
 && unzip -q /tmp/deno.zip -d /usr/local/bin && chmod 755 /usr/local/bin/deno && rm /tmp/deno.zip \
 && deno --version

RUN pip install --index-url "${TORCH_INDEX}" ${TORCH_SPEC}

COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt \
 && python -c "import demucs.pretrained, demucs.apply, pykakasi, pypinyin, korean_romanizer, opencc, unidecode, yt_dlp, fastapi, librosa; print('deps ok')"

# lyrics in the karaoke MP4 (separate layer: keeps the PyTorch layer cached on upgrade)
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/* \
 && ffmpeg -hide_banner -filters 2>/dev/null | grep -q ' ass '

COPY app /app/app
COPY tests /app/tests
COPY VERSION /app/VERSION
COPY scripts/entrypoint.sh /entrypoint.sh
RUN chmod -R a+rX /app && chmod 755 /entrypoint.sh

ENV PYTHONPATH=/data/pylib:/app \
    KARAOKE_DATA=/data \
    TORCH_HOME=/data/models \
    XDG_CACHE_HOME=/data/cache \
    HOME=/tmp

WORKDIR /app
EXPOSE 8120
ENTRYPOINT ["tini", "--", "/entrypoint.sh"]
