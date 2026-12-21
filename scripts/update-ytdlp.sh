#!/usr/bin/env bash
# Update yt-dlp inside the running container (persists in the data volume's pylib/).
set -euo pipefail
podman exec karaoke pip install -q --upgrade --no-deps --target /data/pylib yt-dlp
podman exec karaoke python -c 'import yt_dlp.version as v; print("yt-dlp", v.__version__)'
