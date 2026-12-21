#!/usr/bin/env bash
# Remove the karaoke service. Data is kept unless --purge-data.
#   ./scripts/uninstall.sh [--purge-image] [--purge-secrets] [--purge-data]
set -euo pipefail
DATA_DIR="${DATA_DIR:-/mnt/expansion/karaoke}"
UNIT_DIR="$HOME/.config/containers/systemd"
PI=0 PS=0 PD=0
for a in "$@"; do case "$a" in
  --purge-image) PI=1 ;; --purge-secrets) PS=1 ;; --purge-data) PD=1 ;;
  *) echo "unknown option: $a" >&2; exit 2 ;; esac; done

systemctl --user stop karaoke.service karaoke-tunnel.service 2>/dev/null || true
rm -f "$UNIT_DIR/karaoke.container" "$UNIT_DIR/karaoke-tunnel.container"
systemctl --user daemon-reload
echo "✔ 服務已移除（設定檔保留在 ~/.config/karaoke）"
if [ "$PI" -eq 1 ]; then podman rmi -f localhost/karaoke:latest || true; echo "✔ 映像已刪除"; fi
if [ "$PS" -eq 1 ]; then
  for s in karaoke-password karaoke-session-key karaoke-tunnel-token; do podman secret rm "$s" 2>/dev/null || true; done
  echo "✔ secrets 已刪除"
fi
if [ "$PD" -eq 1 ]; then
  read -r -p "確定刪除 $DATA_DIR 內所有歌曲與歌詞？輸入 yes：" ans
  if [ "$ans" = "yes" ]; then rm -rf -- "${DATA_DIR:?}"; echo "✔ 資料已刪除"; else echo "取消"; fi
else
  echo "資料保留在 $DATA_DIR"
fi
