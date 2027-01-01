#!/usr/bin/env bash
# SHΞN unified streamer: IPTV (HLS), direct media, audio/music links -> Telegram RTMPS.
# Usage: shen_stream.sh <source_type> <source_url> <rtmps_url> <quality> <loop>
set -u

SOURCE_TYPE="${1:-media}"
SOURCE_URL="${2:-}"
RTMPS_URL="${3:-}"
QUALITY="${4:-480p}"
LOOP="${5:-true}"

if [ -z "$SOURCE_URL" ] || [ -z "$RTMPS_URL" ]; then
  echo "::error::source_url and RTMPS destination are required"
  exit 1
fi

case "$QUALITY" in
  360p) HEIGHT=360; VBITRATE=550k; FPS=24 ;;
  720p) HEIGHT=720; VBITRATE=2500k ;;
  1080p) HEIGHT=1080; VBITRATE=4500k ;;
  *) HEIGHT=480; VBITRATE=1200k ;;
esac

FPS="${FPS:-30}"
VF="scale=-2:${HEIGHT}:flags=bilinear,fps=${FPS},format=yuv420p"
COMMON_OUT=(-c:v libx264 -preset superfast -b:v "$VBITRATE" -maxrate "$VBITRATE" -bufsize 1100k -g 48 -c:a aac -b:a 96k -ar 44100 -ac 2 -f flv "$RTMPS_URL")

is_audio_url() {
  case "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed 's/[?#].*$//')" in
    *.mp3|*.m4a|*.aac|*.ogg|*.opus|*.wav|*.flac) return 0 ;;
    *) return 1 ;;
  esac
}

stream_once() {
  if is_audio_url "$SOURCE_URL"; then
    BG="assets/background.jpg"
    if [ -s "$BG" ]; then
      ffmpeg -hide_banner -loglevel warning -re -loop 1 -i "$BG" -re -i "$SOURCE_URL" \
        -map 0:v -map 1:a -vf "$VF" -shortest "${COMMON_OUT[@]}"
    else
      ffmpeg -hide_banner -loglevel warning -re -f lavfi -i "color=c=black:s=854x480:r=30" -re -i "$SOURCE_URL" \
        -map 0:v -map 1:a -vf "$VF" -shortest "${COMMON_OUT[@]}"
    fi
  elif [ "$SOURCE_TYPE" = "iptv" ] || printf '%s' "$SOURCE_URL" | grep -qi '\.m3u8'; then
    # Live IPTV/HLS: start 3 segments (~15s) behind the live edge as a jitter
    # buffer and read at exactly realtime rate, so network hiccups do not
    # starve the RTMP output. Timestamps are rebuilt from frame/sample counts
    # because HLS timestamps can start at a huge offset and stall pacing.
    ffmpeg -hide_banner -loglevel warning \
      -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 10 \
      -readrate 1.0 -live_start_index -3 \
      -i "$SOURCE_URL" \
      -map 0:v:0 -map 0:a:0? \
      -vf "$VF,setpts=N/(${FPS}*TB)" \
      -af "aresample=44100,asetpts=N/SR/TB" \
      -max_muxing_queue_size 4096 "${COMMON_OUT[@]}"
  else
    # Direct video file: pace at native rate, reconnect on network drops.
    ffmpeg -hide_banner -loglevel warning \
      -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 10 \
      -re -i "$SOURCE_URL" \
      -map 0:v:0 -map 0:a:0? -vf "$VF" "${COMMON_OUT[@]}"
  fi
}

CYCLE_ON_MINUTES="${CYCLE_ON_MINUTES:-0}"
CYCLE_OFF_MINUTES="${CYCLE_OFF_MINUTES:-30}"
echo "SHEN streamer: type=$SOURCE_TYPE quality=$QUALITY loop=$LOOP cycle_on=${CYCLE_ON_MINUTES}m cycle_off=${CYCLE_OFF_MINUTES}m"
while true; do
  if [ "$CYCLE_ON_MINUTES" -gt 0 ] 2>/dev/null; then
    CYCLE_START=$(date +%s)
    stream_once &
    STREAM_PID=$!
    (
      sleep "$((CYCLE_ON_MINUTES * 60))"
      echo "Cycle of ${CYCLE_ON_MINUTES}m finished; stopping ffmpeg for ${CYCLE_OFF_MINUTES}m rest..."
      pkill -INT -x ffmpeg 2>/dev/null || true
      sleep 15
      pkill -KILL -x ffmpeg 2>/dev/null || true
    ) &
    TIMER_PID=$!
    wait "$STREAM_PID"
    code=$?
    kill "$TIMER_PID" 2>/dev/null || true
    echo "ffmpeg exited with code $code"
    if [ "$LOOP" != "true" ]; then
      exit "$code"
    fi
    ELAPSED=$(( $(date +%s) - CYCLE_START ))
    if [ "$ELAPSED" -lt $((CYCLE_ON_MINUTES * 60 - 60)) ]; then
      echo "Stream ended early after ${ELAPSED}s; retrying in 10s instead of resting..."
      sleep 10
    else
      echo "Resting ${CYCLE_OFF_MINUTES}m before next cycle..."
      sleep "$((CYCLE_OFF_MINUTES * 60))"
    fi
  else
    stream_once
    code=$?
    echo "ffmpeg exited with code $code"
    if [ "$LOOP" != "true" ]; then
      exit "$code"
    fi
    echo "Restarting stream in 5s (loop mode)..."
    sleep 5
  fi
done
