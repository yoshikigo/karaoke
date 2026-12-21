#!/usr/bin/env bash
# Karaoke installer — rootless Podman + Quadlet, run as henri (NOT root).
#   ./scripts/install.sh               # install / upgrade
#   ./scripts/install.sh --rebuild     # force image rebuild
#   ./scripts/install.sh --smoke       # run scripts/smoke.sh afterwards
#   ./scripts/install.sh --own-tunnel  # also install a dedicated cloudflared tunnel unit
#   DATA_DIR=/mnt/expansion/karaoke PORT=8120 ./scripts/install.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="${DATA_DIR:-/mnt/expansion/karaoke}"
PORT="${PORT:-8120}"
IMAGE="localhost/karaoke:latest"
UNIT_DIR="$HOME/.config/containers/systemd"
CONF_DIR="$HOME/.config/karaoke"
ENV_FILE="$CONF_DIR/karaoke.env"
REBUILD=0 SMOKE=0 OWN_TUNNEL=0 FORCE=0

for a in "$@"; do
  case "$a" in
    --rebuild) REBUILD=1 ;;
    --smoke) SMOKE=1 ;;
    --own-tunnel) OWN_TUNNEL=1 ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

c_ok()   { printf '\033[32m✔\033[0m %s\n' "$*"; }
c_warn() { printf '\033[33m!\033[0m %s\n' "$*"; }
c_err()  { printf '\033[31m✘\033[0m %s\n' "$*" >&2; }
step()   { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die()    { c_err "$*"; exit 1; }

[ "$(id -u)" -ne 0 ] || die "請用一般使用者（henri）執行，不要用 root / sudo"

# ------------------------------------------------------------------ 1. prerequisites
step "1/9 檢查環境"
command -v podman >/dev/null || die "找不到 podman"
command -v curl >/dev/null || die "找不到 curl"
systemctl --user show-environment >/dev/null 2>&1 || die "systemctl --user 無法使用（請在 henri 的登入 session 執行）"
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || echo no)" != "yes" ]; then
  c_warn "linger 未開啟，登出後服務會停止：sudo loginctl enable-linger $USER"
else c_ok "linger 已開啟"; fi

GPU=1
if ! command -v nvidia-smi >/dev/null || ! nvidia-smi -L >/dev/null 2>&1; then
  c_warn "nvidia-smi 無法使用 → 人聲分離改用 CPU（每首約 2–4 分鐘）"; GPU=0
elif ! (command -v nvidia-ctk >/dev/null && nvidia-ctk cdi list 2>/dev/null | grep -q 'nvidia.com/gpu=all'); then
  c_warn "找不到 NVIDIA CDI 規格 nvidia.com/gpu=all。請執行："
  echo "    sudo pacman -S --needed nvidia-container-toolkit && sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml"
  if [ "$FORCE" -ne 1 ]; then
    c_warn "暫時改用 CPU 模式安裝（之後產生 CDI 再重跑 install.sh 即可）"; GPU=0
  fi
else c_ok "GPU CDI：nvidia.com/gpu=all"; fi
if [ -f "$UNIT_DIR/asr-server.container" ]; then
  gpu_line="$(grep -E '^(AddDevice|Device)=' "$UNIT_DIR/asr-server.container" | head -n1 || true)"
  [ -n "$gpu_line" ] && echo "  （asr-server 使用：$gpu_line）"
fi

# ------------------------------------------------------------------ 2. data dir
step "2/9 資料目錄 $DATA_DIR"
MNT="$(dirname "$DATA_DIR")"
if ! findmnt -T "$MNT" >/dev/null 2>&1; then die "$MNT 不存在"; fi
MNT_TARGET="$(findmnt -n -o TARGET -T "$MNT")"
FSTYPE="$(findmnt -n -o FSTYPE -T "$MNT")"
OPTS="$(findmnt -n -o OPTIONS -T "$MNT")"
if [ "$MNT_TARGET" = "/" ]; then
  [ "$FORCE" -eq 1 ] || die "$MNT 沒有掛載外接硬碟（目前在根目錄檔案系統上）。請先掛載，或加 --force"
fi
echo "  掛載點 $MNT_TARGET（$FSTYPE）"
mkdir -p "$DATA_DIR" 2>/dev/null || true
if ! touch "$DATA_DIR/.write-test" 2>/dev/null; then
  c_err "$USER 無法寫入 $DATA_DIR"
  case "$FSTYPE" in
    exfat|vfat|ntfs|ntfs3|fuseblk)
      echo "  這是 $FSTYPE，需要用 uid/gid 掛載。/etc/fstab 範例（UUID 用 lsblk -f 查）："
      echo "    UUID=XXXX  $MNT_TARGET  $FSTYPE  uid=1000,gid=1000,umask=022,nofail,x-systemd.device-timeout=30  0 0" ;;
    *) echo "  sudo mkdir -p $DATA_DIR && sudo chown $USER: $DATA_DIR" ;;
  esac
  exit 1
fi
rm -f "$DATA_DIR/.write-test"
case "$FSTYPE" in exfat|vfat|ntfs|ntfs3|fuseblk)
  echo "$OPTS" | grep -q "uid=$(id -u)" || c_warn "$FSTYPE 沒有 uid=$(id -u) 掛載選項；目前可寫，但容器內權限可能不同" ;;
esac
c_ok "可寫入"

# ------------------------------------------------------------------ 3. asr-server
step "3/9 asr-server"
if models="$(curl -fsS --max-time 5 http://127.0.0.1:8098/v1/models 2>/dev/null)"; then
  c_ok "asr-server 可連線：$(echo "$models" | tr -d '\n' | grep -o '"id" *: *"[^"]*"' | sed 's/.*"\([^"]*\)"$/\1/' | paste -sd, -)"
else
  c_warn "asr-server (127.0.0.1:8098) 無回應 — 有 LRCLIB 歌詞的歌仍可用，其餘會在「取得歌詞」階段失敗"
fi

# ------------------------------------------------------------------ 4. port
step "4/9 連接埠 $PORT"
if ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q .; then
  if podman container exists karaoke 2>/dev/null; then c_ok "被既有的 karaoke 容器使用（升級）"
  else die "連接埠 $PORT 已被佔用。改用：PORT=8121 $0"; fi
else c_ok "可用"; fi

# ------------------------------------------------------------------ 5. secrets
step "5/9 密碼（podman secret）"
if podman secret exists karaoke-password 2>/dev/null; then
  c_ok "karaoke-password 已存在（要改密碼：podman secret rm karaoke-password 後重跑）"
else
  while :; do
    read -r -s -p "  設定網站密碼（給你和朋友登入用）: " p1; echo
    read -r -s -p "  再輸入一次: " p2; echo
    [ -n "$p1" ] && [ "$p1" = "$p2" ] && break
    c_warn "兩次不一致或空白，重來"
  done
  printf '%s' "$p1" | podman secret create karaoke-password - >/dev/null
  unset p1 p2
  c_ok "已建立 karaoke-password"
fi
if ! podman secret exists karaoke-session-key 2>/dev/null; then
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' | podman secret create karaoke-session-key - >/dev/null
  c_ok "已產生 karaoke-session-key"
else c_ok "karaoke-session-key 已存在"; fi

# ------------------------------------------------------------------ 6. env file
step "6/9 設定檔 $ENV_FILE"
mkdir -p "$CONF_DIR"
if [ ! -f "$ENV_FILE" ]; then
  cp "$HERE/quadlet/karaoke.env.example" "$ENV_FILE"
  [ "$GPU" -eq 1 ] || sed -i 's/^DEMUCS_DEVICE=.*/DEMUCS_DEVICE=cpu/' "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  c_ok "已建立（之後填 CF_ACCESS_TEAM_DOMAIN / CF_ACCESS_AUD）"
else
  added=0
  while IFS= read -r line; do
    case "$line" in ''|\#*) continue ;; esac
    key="${line%%=*}"
    if ! grep -q "^${key}=" "$ENV_FILE"; then echo "$line" >> "$ENV_FILE"; added=$((added+1)); fi
  done < "$HERE/quadlet/karaoke.env.example"
  c_ok "保留既有設定（補上 $added 個新欄位）"
fi

# ------------------------------------------------------------------ 7. image
step "7/9 建置映像 $IMAGE"
if [ "$REBUILD" -eq 1 ] || ! podman image exists "$IMAGE"; then
  echo "  第一次建置會下載 PyTorch（CUDA，約 3 GB），需要 5–15 分鐘…"
  podman build -t "$IMAGE" -f "$HERE/Containerfile" "$HERE"
  c_ok "建置完成"
else c_ok "映像已存在（--rebuild 可強制重建）"; fi

# ------------------------------------------------------------------ 8. quadlet
step "8/9 安裝 Quadlet 並啟動"
mkdir -p "$UNIT_DIR"
sed -e "s#__DATA_DIR__#$DATA_DIR#g" -e "s#__PORT__#$PORT#g" "$HERE/quadlet/karaoke.container" > "$UNIT_DIR/karaoke.container"
[ "$GPU" -eq 1 ] || sed -i 's/^AddDevice=nvidia.com\/gpu=all/# AddDevice=nvidia.com\/gpu=all  (GPU not available at install time)/' "$UNIT_DIR/karaoke.container"
if [ "$OWN_TUNNEL" -eq 1 ]; then
  if ! podman secret exists karaoke-tunnel-token 2>/dev/null; then
    read -r -s -p "  貼上 Cloudflare Tunnel token: " tok; echo
    printf '%s' "$tok" | podman secret create karaoke-tunnel-token - >/dev/null; unset tok
  fi
  cp "$HERE/quadlet/karaoke-tunnel.container" "$UNIT_DIR/karaoke-tunnel.container"
fi
systemctl --user daemon-reload
systemctl --user restart karaoke.service
[ "$OWN_TUNNEL" -eq 1 ] && systemctl --user restart karaoke-tunnel.service
echo -n "  等待服務啟動（第一次會更新 yt-dlp）"
for _ in $(seq 1 90); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then echo; c_ok "服務已啟動"; break; fi
  echo -n "."; sleep 2
done
if ! curl -fsS --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo; c_err "服務沒有起來，看 log：journalctl --user -u karaoke -n 80 --no-pager"; exit 1
fi
curl -fsS "http://127.0.0.1:$PORT/api/health"; echo
if [ "$GPU" -eq 1 ]; then
  cuda="$(podman exec karaoke python -c 'import torch;print(torch.cuda.is_available())' 2>/dev/null || echo error)"
  [ "$cuda" = "True" ] && c_ok "容器內 CUDA 可用" || c_warn "容器內 CUDA 不可用（$cuda）— 會用 CPU 分離"
fi

# ------------------------------------------------------------------ 9. tunnel
step "9/9 Cloudflare"
TUN="$UNIT_DIR/hermes-tunnel.container"
if [ "$OWN_TUNNEL" -eq 1 ]; then
  c_ok "已安裝 karaoke-tunnel；在 Cloudflare 該 tunnel 加 Public Hostname：karaoke.yoshikigo.top → http://localhost:$PORT"
elif [ -f "$TUN" ]; then
  if grep -q '^Network=host' "$TUN"; then
    c_ok "hermes-tunnel 使用 Network=host → Public Hostname 的 Service 填：http://localhost:$PORT"
  else
    c_warn "hermes-tunnel 沒有 Network=host，容器內的 localhost 不是主機。兩個選擇："
    echo "    a) 在 $TUN 的 [Container] 加 Network=host，然後 systemctl --user daemon-reload && systemctl --user restart hermes-tunnel"
    echo "       （LINE webhook 的 service 也要改成 http://localhost:8646）"
    echo "    b) 改用獨立 tunnel：$0 --own-tunnel"
  fi
else
  c_warn "找不到 $TUN；可用 --own-tunnel 安裝獨立 tunnel"
fi
echo
echo "接下來（詳見 docs/cloudflare.md）："
echo "  1. Zero Trust → Networks → Tunnels → arch-hermes → Public Hostname：karaoke.yoshikigo.top → http://localhost:$PORT"
echo "  2. Zero Trust → Access → Applications：karaoke.yoshikigo.top，Email OTP 只允許你的信箱"
echo "  3. 把 Access 的 team domain 和 AUD 填進 $ENV_FILE，再 systemctl --user restart karaoke"
echo "  本機測試：ssh -L $PORT:127.0.0.1:$PORT arch，瀏覽 http://127.0.0.1:$PORT（需在 env 暫設 COOKIE_SECURE=0）"

[ "$SMOKE" -eq 1 ] && PORT="$PORT" "$HERE/scripts/smoke.sh"
exit 0
