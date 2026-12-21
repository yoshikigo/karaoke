#!/bin/sh
# Container entrypoint: prepare /data, optionally refresh yt-dlp, start uvicorn.
set -eu

DATA="${KARAOKE_DATA:-/data}"
PORT="${KARAOKE_PORT:-8120}"

if ! mkdir -p "$DATA/songs" "$DATA/models" "$DATA/cache" "$DATA/pylib" "$DATA/tmp" 2>/dev/null \
   || ! touch "$DATA/.write-test" 2>/dev/null; then
  echo "[karaoke] ERROR: $DATA is not writable by uid $(id -u)." >&2
  echo "[karaoke] If /mnt/expansion is exFAT/NTFS, mount it with uid=1000,gid=1000 (see README)." >&2
  exit 1
fi
rm -f "$DATA/.write-test"

if [ "${YTDLP_AUTOUPDATE:-1}" = "1" ]; then
  echo "[karaoke] updating yt-dlp into $DATA/pylib ..."
  if timeout 180 pip install -q --upgrade --no-deps --target "$DATA/pylib" yt-dlp >/tmp/ytdlp-update.log 2>&1; then
    echo "[karaoke] yt-dlp $(python -c 'import yt_dlp.version as v; print(v.__version__)' 2>/dev/null || echo '?')"
  else
    echo "[karaoke] yt-dlp update skipped (offline?): $(tail -n 1 /tmp/ytdlp-update.log)"
  fi
fi

exec uvicorn --factory app.main:create_app \
  --host "${KARAOKE_HOST:-127.0.0.1}" --port "$PORT" --workers 1 \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 \
  --log-level "$(echo "${LOG_LEVEL:-info}" | tr 'A-Z' 'a-z')"
