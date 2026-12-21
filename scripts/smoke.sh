#!/usr/bin/env bash
# End-to-end smoke test against the local service.
#   TEST_URL=https://youtu.be/<id> ./scripts/smoke.sh
# Password is read from the podman secret (or $KARAOKE_PASSWORD).
set -euo pipefail
PORT="${PORT:-8120}"
BASE="http://127.0.0.1:$PORT"
TEST_URL="${TEST_URL:-}"
pass() { printf '\033[32m✔\033[0m %s\n' "$*"; }
fail() { printf '\033[31m✘\033[0m %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || fail "需要 $1"; }
need curl; need python3

curl -fsS "$BASE/api/health" >/dev/null && pass "health" || fail "health"

PW="${KARAOKE_PASSWORD:-}"
if [ -z "$PW" ]; then
  PW="$(podman exec karaoke sh -c 'printf %s "$KARAOKE_PASSWORD"' 2>/dev/null || true)"
fi
[ -n "$PW" ] || fail "拿不到密碼；請設 KARAOKE_PASSWORD=..."

# cookie is Secure → curl won't resend it over http, so pass it by header
COOKIE="$(curl -sS -D - -o /dev/null -H 'Content-Type: application/json' \
  --data "$(python3 -c 'import json,sys;print(json.dumps({"password":sys.argv[1]}))' "$PW")" \
  "$BASE/api/login" | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: \(karaoke_session=[^;]*\).*/\1/p')"
[ -n "$COOKIE" ] && pass "login" || fail "login"
H=(-H "Cookie: $COOKIE")
j() { python3 -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }

curl -fsS "${H[@]}" "$BASE/api/songs" >/dev/null && pass "list songs"

if [ -z "$TEST_URL" ]; then
  echo "（未設定 TEST_URL，跳過完整流程。用法：TEST_URL=https://youtu.be/xxxx $0）"
  exit 0
fi

t0=$(date +%s)
R="$(curl -sS "${H[@]}" -H 'Content-Type: application/json' --data "{\"url\":\"$TEST_URL\"}" "$BASE/api/songs")"
VID="$(echo "$R" | j "d['video_id']")"
JOB="$(echo "$R" | j "d.get('job_id') or ''")"
pass "submitted $VID (job ${JOB:-cached})"
if [ -n "$JOB" ]; then
  last=""
  for _ in $(seq 1 600); do
    S="$(curl -fsS "${H[@]}" "$BASE/api/jobs/$JOB")"
    st="$(echo "$S" | j "d['state']")"; msg="$(echo "$S" | j "str(d.get('progress'))+'% '+str(d.get('message') or '')")"
    [ "$msg" != "$last" ] && echo "   $st $msg" && last="$msg"
    [ "$st" = "done" ] && break
    [ "$st" = failed ] && fail "job failed: $(echo "$S" | j "d.get('error')")"
    sleep 2
  done
  [ "$st" = "done" ] || fail "timeout"
fi
pass "processed in $(( $(date +%s) - t0 ))s"

N="$(curl -fsS "${H[@]}" "$BASE/api/songs/$VID/lyrics" | j "len(d['lines'])")"
SRC="$(curl -fsS "${H[@]}" "$BASE/api/songs/$VID/lyrics" | j "d['source']+' / '+d['language']")"
[ "$N" -ge 1 ] && pass "lyrics: $N lines ($SRC)" || fail "no lyrics"
curl -fsS "${H[@]}" -o /dev/null -r 0-1023 "$BASE/api/songs/$VID/audio/no_vocals?semitone=0" && pass "instrumental audio (range)"

t1=$(date +%s)
R="$(curl -sS "${H[@]}" -H 'Content-Type: application/json' --data '{"semitone":-3}' "$BASE/api/songs/$VID/render")"
RJ="$(echo "$R" | j "d.get('job_id') or ''")"
if [ -n "$RJ" ]; then
  for _ in $(seq 1 300); do
    st="$(curl -fsS "${H[@]}" "$BASE/api/jobs/$RJ" | j "d['state']")"
    [ "$st" = "done" ] && break; [ "$st" = failed ] && fail "render failed"; sleep 1
  done
fi
code="$(curl -sS "${H[@]}" -o /dev/null -w '%{http_code}' "$BASE/api/songs/$VID/audio/vocals?semitone=-3")"
[ "$code" = 200 ] && pass "key -3 rendered in $(( $(date +%s) - t1 ))s" || fail "render audio http $code"
echo "全部通過 🎤  打開 /player?v=$VID 試唱"
