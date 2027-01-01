#!/usr/bin/env bash
# SHΞN YouTube playlist/video -> Telegram RTMPS, nonstop loop.
# Usage: stream_youtube.sh <playlist_or_video_url> <rtmps_url> <max_videos> <quality>
set -u

PLAYLIST_URL="${1:-}"
TG_STREAM_URL="${2:-${TG_STREAM_URL:-}}"
MAX_VIDEOS="${3:-500}"
QUALITY="${4:-360p}"
STREAM_MINUTES="${STREAM_MINUTES:-330}"
DEADLINE=$(( $(date +%s) + STREAM_MINUTES * 60 ))

if [ -z "$PLAYLIST_URL" ] || [ -z "$TG_STREAM_URL" ]; then
  echo "::error::playlist URL and RTMPS destination are required"
  exit 1
fi

case "$QUALITY" in
  360p)  SCALE="640:360";   MAX_H=360;  VBITRATE=550k;  FPS=24 ;;
  480p)  SCALE="854:480";   MAX_H=480;  VBITRATE=900k;  FPS=25 ;;
  1080p) SCALE="1920:1080"; MAX_H=1080; VBITRATE=2200k; FPS=25 ;;
  *)     SCALE="1280:720";  MAX_H=720;  VBITRATE=1500k; FPS=25 ;;
esac
FORMAT="bv*[height<=${MAX_H}]+ba/b[height<=${MAX_H}]/bv*+ba/best"
NODE_BIN="$(command -v node || echo node)"

echo "SHEN YouTube streamer: source=$PLAYLIST_URL quality=$QUALITY max=$MAX_VIDEOS window=${STREAM_MINUTES}m"

COOKIE_ARGS=()
if [ -n "${YOUTUBE_COOKIES:-}" ]; then
  if printf '%s' "$YOUTUBE_COOKIES" | grep -q "Netscape HTTP Cookie File"; then
    printf '%s\n' "$YOUTUBE_COOKIES" | tr -d '\r' > /tmp/youtube_cookies.txt
  else
    (printf '%s' "$YOUTUBE_COOKIES" | base64 -d 2>/dev/null || printf '%s\n' "$YOUTUBE_COOKIES") | tr -d '\r' > /tmp/youtube_cookies.txt
  fi
  [ -s /tmp/youtube_cookies.txt ] && COOKIE_ARGS=(--cookies /tmp/youtube_cookies.txt)
  echo "Cookies configured ($(wc -l < /tmp/youtube_cookies.txt) lines)."
fi

cleanup() { pkill -TERM -x ffmpeg 2>/dev/null || true; rm -f /tmp/youtube_cookies.txt; exit 0; }
trap cleanup INT TERM

# Resolve direct stream URLs for one video; prints 1 or 2 lines (video[, audio]).
POT_ARGS=()
if curl -s -m 3 http://127.0.0.1:4416/ping >/dev/null 2>&1; then
  POT_ARGS=(--extractor-args "youtubepot-bgutilhttp:base_url=http://127.0.0.1:4416")
  echo "PO-token provider detected."
fi
BOTCHECK=0
resolve_urls() {
  local vid="$1" out client
  for client in "default" "android_vr" "mweb,tv,web_safari"; do
    CLIENT_ARGS=()
    [ "$client" != "default" ] && CLIENT_ARGS=(--extractor-args "youtube:player-client=${client}")
    out=$(yt-dlp "${COOKIE_ARGS[@]}" "${CLIENT_ARGS[@]}" "${POT_ARGS[@]}" \
      --js-runtimes "node:${NODE_BIN}" --remote-components ejs:github \
      --socket-timeout 35 --no-playlist --no-warnings \
      -f "$FORMAT" -g "https://www.youtube.com/watch?v=${vid}" 2>/tmp/ytdlp.err) && [ -n "$out" ] && { printf '%s\n' "$out"; return 0; }
    echo "  resolve failed (clients=$client): $(tail -1 /tmp/ytdlp.err 2>/dev/null)" >&2
    grep -qi "Sign in to confirm" /tmp/ytdlp.err 2>/dev/null && BOTCHECK=1
    sleep 3
  done
  return 1
}

fetch_ids() {
  local attempt
  for attempt in 1 2 3; do
    yt-dlp "${COOKIE_ARGS[@]}" \
      --js-runtimes "node:${NODE_BIN}" \
      --flat-playlist --no-warnings --print id "$PLAYLIST_URL" 2>/tmp/ytdlp.err | head -n "$MAX_VIDEOS"
    [ "${PIPESTATUS[0]}" -eq 0 ] && return 0
    echo "Playlist fetch attempt $attempt failed: $(tail -1 /tmp/ytdlp.err)" >&2
    sleep 10
  done
  return 1
}

stream_item() {
  local vid="$1" remaining file client ok=0
  remaining=$(( DEADLINE - $(date +%s) ))
  [ "$remaining" -le 20 ] && return 2
  rm -f /tmp/shen_item.*
  # Download first with yt-dlp (sends cookies/headers googlevideo requires);
  # direct ffmpeg on googlevideo URLs gets HTTP 403.
  for client in "default" "android_vr" "mweb,tv,web_safari"; do
    CLIENT_ARGS=()
    [ "$client" != "default" ] && CLIENT_ARGS=(--extractor-args "youtube:player-client=${client}")
    if yt-dlp "${COOKIE_ARGS[@]}" "${CLIENT_ARGS[@]}" "${POT_ARGS[@]}" \
        --js-runtimes "node:${NODE_BIN}" --remote-components ejs:github \
        --socket-timeout 35 --no-playlist --no-warnings --no-progress \
        -f "$FORMAT" --merge-output-format mp4 \
        -o "/tmp/shen_item.%(ext)s" "https://www.youtube.com/watch?v=${vid}" 2>/tmp/ytdlp.err; then
      ok=1; break
    fi
    echo "  download failed (clients=$client): $(tail -1 /tmp/ytdlp.err 2>/dev/null)" >&2
    grep -qi "Sign in to confirm" /tmp/ytdlp.err 2>/dev/null && BOTCHECK=1
    sleep 3
  done
  [ "$ok" -eq 1 ] || return 1
  file=$(ls /tmp/shen_item.* 2>/dev/null | head -1)
  [ -n "$file" ] && [ -s "$file" ] || return 1
  remaining=$(( DEADLINE - $(date +%s) ))
  [ "$remaining" -le 20 ] && { rm -f /tmp/shen_item.*; return 2; }
  echo "Streaming $vid from downloaded file (window left ${remaining}s)..."
  timeout --signal=INT --kill-after=15s "${remaining}s" ffmpeg -hide_banner -loglevel info -stats_period 30 \
    -re -i "$file" \
    -map 0:v:0 -map 0:a:0? \
    -vf "scale=${SCALE}:force_original_aspect_ratio=decrease,pad=${SCALE}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=${FPS},format=yuv420p" \
    -c:v libx264 -preset superfast -b:v "$VBITRATE" -maxrate "$VBITRATE" -bufsize 1100k -g 48 \
    -c:a aac -b:a 96k -ar 44100 -ac 2 -max_muxing_queue_size 4096 \
    -f flv "$TG_STREAM_URL"
  local code=$?
  rm -f /tmp/shen_item.*
  return $code
}

ROUND=0
while true; do
  ROUND=$((ROUND + 1))
  echo "Fetching playlist (round $ROUND)..."
  mapfile -t VIDEO_IDS < <(fetch_ids)
  if [ "${#VIDEO_IDS[@]}" -eq 0 ]; then
    echo "::error::No videos extracted from $PLAYLIST_URL"
    exit 1
  fi
  echo "Found ${#VIDEO_IDS[@]} video(s)."
  STREAMED=0
  for idx in "${!VIDEO_IDS[@]}"; do
    [ "$(date +%s)" -ge $((DEADLINE - 20)) ] && break
    vid="${VIDEO_IDS[$idx]}"
    [ -z "$vid" ] && continue
    echo "[$((idx+1))/${#VIDEO_IDS[@]}] https://www.youtube.com/watch?v=$vid"
    stream_item "$vid"
    code=$?
    if [ "$code" -eq 2 ]; then break; fi
    if [ "$code" -eq 0 ] || [ "$code" -eq 124 ]; then
      STREAMED=$((STREAMED + 1))
    else
      echo "Item $vid failed/skipped (code $code); advancing..."
      if [ "$BOTCHECK" -eq 1 ] && [ "$STREAMED" -eq 0 ] && [ "$idx" -ge 4 ]; then
        echo "::error::YouTube bot-check (Sign in to confirm) blocks this runner IP and no YOUTUBE_COOKIES secret is configured. Add Netscape cookies as Actions secret YOUTUBE_COOKIES. Aborting instead of cycling silently."
        exit 1
      fi
      sleep 2
    fi
  done
  echo "Round $ROUND done: streamed=$STREAMED/${#VIDEO_IDS[@]}"
  if [ "$(date +%s)" -ge $((DEADLINE - 20)) ]; then
    echo "Stream window finished; next cycle will be queued by the workflow."
    exit 0
  fi
  if [ "$STREAMED" -eq 0 ]; then
    echo "::error::No item could be streamed this round (YouTube extraction blocked?)"
    exit 1
  fi
  echo "Looping playlist from beginning..."
  sleep 2
done
