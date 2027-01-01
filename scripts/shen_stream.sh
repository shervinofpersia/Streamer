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
  720p) HEIGHT=720; VBITRATE=2500k ;;
  1080p) HEIGHT=1080; VBITRATE=4500k ;;
  *) HEIGHT=480; VBITRATE=1200k ;;
esac

VF="scale=-2:${HEIGHT}:flags=bilinear,fps=30,format=yuv420p"
COMMON_OUT=(-c:v libx264 -preset veryfast -b:v "$VBITRATE" -maxrate "$VBITRATE" -bufsize 2400k -g 60 -c:a aac -b:a 128k -ar 44100 -ac 2 -f flv "$RTMPS_URL")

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
  else
    # IPTV/HLS and direct video: reconnect on transient network drops.
    ffmpeg -hide_banner -loglevel warning \
      -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 10 \
      -re -i "$SOURCE_URL" \
      -map 0:v:0 -map 0:a:0? -vf "$VF" "${COMMON_OUT[@]}"
  fi
}

echo "SHEN streamer: type=$SOURCE_TYPE quality=$QUALITY loop=$LOOP"
while true; do
  stream_once
  code=$?
  echo "ffmpeg exited with code $code"
  if [ "$LOOP" != "true" ]; then
    exit "$code"
  fi
  echo "Restarting stream in 5s (loop mode)..."
  sleep 5
done
