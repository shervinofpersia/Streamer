#!/usr/bin/env python3
"""Live SMS overlay for Telegram RTMP.

Scrapes the active public virtual number and recent inbox messages from
onlinesim.io and renders a high-contrast 1280x720 broadcast overlay.
"""
import argparse
import datetime as dt
import html as html_lib
import os
import random
import re
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PAGE_URL = "https://onlinesim.io/free_numbers/united-kingdom"
W, H = 1280, 720
POLL_SECONDS = 60
RETRY_SECONDS = 10

BG = (7, 11, 19)
PANEL = (16, 24, 38)
PANEL2 = (21, 32, 49)
NUMBER_BG = (8, 16, 28)
LINE = (43, 59, 82)
WHITE = (238, 244, 255)
MUTED = (139, 156, 181)
GREEN = (101, 226, 190)
AMBER = (245, 196, 104)
RED = (255, 83, 105)
ACCENT = (104, 83, 224)


def font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for name in candidates:
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()


F_TITLE = font(27, True)
F_SUB = font(12, True)
F_COUNTRY = font(16, True)
F_BADGE = font(14, True)
F_NUMBER = font(30, True)
F_NUMBER_SUB = font(13, True)
F_SENDER = font(17, True)
F_BODY = font(15)
F_SMALL = font(12)

COUNTRY_MAP = {
    "united-kingdom": ("United Kingdom", "GB", r"\+44[\d\s\-]{9,16}"),
    "uk": ("United Kingdom", "GB", r"\+44[\d\s\-]{9,16}"),
    "germany": ("Germany", "DE", r"\+49[\d\s\-]{9,16}"),
    "france": ("France", "FR", r"\+33[\d\s\-]{8,15}"),
    "netherlands": ("Netherlands", "NL", r"\+31[\d\s\-]{8,15}"),
    "united-states": ("United States", "US", r"\+1[\d\s\-]{9,15}"),
    "usa": ("United States", "US", r"\+1[\d\s\-]{9,15}"),
    "canada": ("Canada", "CA", r"\+1[\d\s\-]{9,15}"),
    "spain": ("Spain", "ES", r"\+34[\d\s\-]{8,15}"),
    "italy": ("Italy", "IT", r"\+39[\d\s\-]{8,15}"),
    "poland": ("Poland", "PL", r"\+48[\d\s\-]{8,15}"),
    "sweden": ("Sweden", "SE", r"\+46[\d\s\-]{8,15}"),
    "norway": ("Norway", "NO", r"\+47[\d\s\-]{7,15}"),
    "finland": ("Finland", "FI", r"\+358[\d\s\-]{7,15}"),
    "austria": ("Austria", "AT", r"\+43[\d\s\-]{8,15}"),
    "belgium": ("Belgium", "BE", r"\+32[\d\s\-]{8,15}"),
    "switzerland": ("Switzerland", "CH", r"\+41[\d\s\-]{8,15}"),
    "ireland": ("Ireland", "IE", r"\+353[\d\s\-]{8,15}"),
    "portugal": ("Portugal", "PT", r"\+351[\d\s\-]{8,15}"),
    "australia": ("Australia", "AU", r"\+61[\d\s\-]{8,15}"),
    "russia": ("Russia", "RU", r"\+7[\d\s\-]{9,15}"),
    "ukraine": ("Ukraine", "UA", r"\+380[\d\s\-]{8,15}"),
    "romania": ("Romania", "RO", r"\+40[\d\s\-]{8,15}"),
    "czech-republic": ("Czech Republic", "CZ", r"\+420[\d\s\-]{8,15}"),
}


def strip_html(value):
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_number(value):
    """Clean a phone number string: keep digits, +, spaces, dashes, parens."""
    if value is None:
        return ""
    text = str(value).strip()
    text = re.sub(r"[\u200B\u200C\u200D\u200E\u200F\uFEFF\u00A0]", "", text)
    text = re.sub(r"[^\d+\-().\s]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def detect_country(url):
    slug = url.rstrip("/").split("/")[-1].lower().replace("_", "-")
    if slug in COUNTRY_MAP:
        name, code, pattern = COUNTRY_MAP[slug]
        return slug, name, code, pattern
    pretty = slug.replace("-", " ").title() or "International"
    return slug, pretty, (slug[:2].upper() if len(slug) >= 2 else "GL"), r"\+\d{1,3}[\d\s\-]{7,16}"


def extract_active_number(raw, pattern):
    """Prefer the active inbox number displayed right above the first SMS item."""
    first_sms_pos = raw.find('class="sms-item')
    header_slice = raw[:first_sms_pos] if first_sms_pos > 0 else raw

    # Exact active-number span used by onlinesim.io Nuxt frontend
    ltr_spans = re.findall(
        r'unicode-bidi:isolate[^>]*>\s*(\+\d[\d\s\-]{7,17})\s*<',
        header_slice,
    )
    if ltr_spans:
        num = normalize_number(ltr_spans[-1])
        if num:
            return num, [normalize_number(n) for n in dict.fromkeys(ltr_spans)]

    # Fallback: last matching country phone number appearing before the first sms-item
    before_matches = [normalize_number(m) for m in re.findall(pattern, header_slice)]
    before_matches = [m for m in before_matches if len(re.sub(r"\D", "", m)) >= 9]
    if before_matches:
        unique = list(dict.fromkeys(before_matches))
        return before_matches[-1], unique

    # Last resort: anywhere on the page matching the country pattern or generic +CC
    all_matches = [normalize_number(m) for m in re.findall(pattern, raw)]
    if not all_matches:
        all_matches = [normalize_number(m) for m in re.findall(r"\+\d{1,3}\s?\d[\d\s\-]{7,15}", raw)]
    all_matches = [m for m in all_matches if 9 <= len(re.sub(r"\D", "", m)) <= 15]
    unique = list(dict.fromkeys(all_matches))
    if unique:
        return unique[0], unique
    return "", []


def scrape_page(url=PAGE_URL):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read().decode("utf-8", "ignore")

    slug, country_name, country_code, pattern = detect_country(url)
    active_number, all_numbers = extract_active_number(raw, pattern)

    messages = []
    articles = re.findall(r'<article[^>]*class="[^"]*sms-item[^"]*"[^>]*>.*?</article>', raw, re.S)
    if not articles:
        articles = re.findall(r"<article[^>]*>.*?</article>", raw, re.S)

    for article in articles:
        header_match = re.search(r"<header[^>]*>(.*?)</header>", article, re.S)
        header_html = header_match.group(1) if header_match else article
        sender = re.search(r"<span>([^<]{1,35})</span>", header_html)
        ago = re.search(
            r'<div[^>]*class="[^"]*ms-auto[^"]*"[^>]*>([^<]+)</div>',
            header_html,
            re.I,
        )
        body = re.search(
            r'<div[^>]*class="body[^"]*"[^>]*>\s*<div[^>]*class="[^"]*mb-4[^"]*"[^>]*>(.*?)</div>',
            article,
            re.S,
        )
        if not body:
            body = re.search(r'<div class="mb-4[^>]*>(.*?)</div>', article, re.S)
        msg_text = strip_html(body.group(1)) if body else ""
        if msg_text:
            messages.append({
                "sender": strip_html(sender.group(1)) if sender else "SMS",
                "data_humans": strip_html(ago.group(1)) if ago else "",
                "text": msg_text,
            })

    if not active_number:
        return None

    return {
        "country_id": "web",
        "country": country_name,
        "slug": slug,
        "code": country_code,
        "number": active_number,
        "other_numbers": [n for n in all_numbers if n != active_number][:4],
        "messages": messages[:6],
        "last_time": dt.datetime.now(dt.timezone.utc),
    }


def clean_message(value):
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"https?://\S+", "[link hidden]", text, flags=re.I)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[email hidden]", text, flags=re.I)
    return text[:220]


def ellipsize(draw, text, fnt, max_width):
    original = str(text)
    if draw.textbbox((0, 0), original, font=fnt)[2] <= max_width:
        return original
    trimmed = original
    while trimmed and draw.textbbox((0, 0), trimmed + "…", font=fnt)[2] > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + "…") if trimmed else ""


def draw_country_badge(draw, x, y, code):
    """Draw a crisp country code badge (avoids missing emoji glyphs in DejaVu)."""
    w, h = 44, 30
    if code == "GB":
        draw.rounded_rectangle((x, y, x + w, y + h), radius=6, fill=(1, 33, 105), outline=LINE, width=1)
        # White diagonals and cross
        draw.line((x + 2, y + 2, x + w - 2, y + h - 2), fill=(255, 255, 255), width=5)
        draw.line((x + w - 2, y + 2, x + 2, y + h - 2), fill=(255, 255, 255), width=5)
        draw.line((x + 2, y + 2, x + w - 2, y + h - 2), fill=(200, 16, 46), width=2)
        draw.line((x + w - 2, y + 2, x + 2, y + h - 2), fill=(200, 16, 46), width=2)
        draw.rectangle((x + 1, y + h // 2 - 4, x + w - 1, y + h // 2 + 4), fill=(255, 255, 255))
        draw.rectangle((x + w // 2 - 4, y + 1, x + w // 2 + 4, y + h - 1), fill=(255, 255, 255))
        draw.rectangle((x + 1, y + h // 2 - 2, x + w - 1, y + h // 2 + 2), fill=(200, 16, 46))
        draw.rectangle((x + w // 2 - 2, y + 1, x + w // 2 + 2, y + h - 1), fill=(200, 16, 46))
        draw.rounded_rectangle((x, y, x + w, y + h), radius=6, outline=(120, 145, 180), width=1)
    else:
        draw.rounded_rectangle((x, y, x + w, y + h), radius=6, fill=(38, 54, 80), outline=GREEN, width=1)
        bbox = draw.textbbox((0, 0), code[:2], font=F_BADGE)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((x + (w - tw) // 2 - bbox[0], y + (h - th) // 2 - bbox[1]), code[:2], font=F_BADGE, fill=WHITE)


def render(cards, updated, status_note=""):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    # Top header bar
    draw.rounded_rectangle((20, 18, W - 20, 82), radius=16, fill=PANEL, outline=LINE, width=2)
    draw.rounded_rectangle((38, 31, 76, 69), radius=10, fill=ACCENT)
    logo_bbox = draw.textbbox((0, 0), "S", font=font(24, True))
    draw.text(
        (38 + (38 - (logo_bbox[2] - logo_bbox[0])) // 2 - logo_bbox[0],
         31 + (38 - (logo_bbox[3] - logo_bbox[1])) // 2 - logo_bbox[1]),
        "S",
        font=font(24, True),
        fill=WHITE,
    )
    draw.text((92, 27), "SHΞN™ ZERO", font=F_TITLE, fill=WHITE)
    draw.text((94, 58), "PUBLIC SMS MONITOR  /  LIVE FEED", font=F_SUB, fill=MUTED)
    draw.ellipse((1040, 43, 1052, 55), fill=RED)
    draw.text((1061, 41), "LIVE", font=F_SUB, fill=(255, 130, 145))
    draw.text((1118, 42), updated, font=F_SMALL, fill=MUTED)

    gap, left, top = 14, 20, 98
    active = [card for card in cards if card]
    slots = len(active) if active else 1
    card_w = (W - 2 * left - (slots - 1) * gap) // slots
    card_h = H - top - 42

    for index in range(slots):
        x = left + index * (card_w + gap)
        card = active[index] if index < len(active) else None
        draw.rounded_rectangle((x, top, x + card_w, top + card_h), radius=15,
                               fill=PANEL, outline=LINE, width=2)
        if not card:
            draw.text((x + 28, top + 40), "CONNECTING TO LIVE SMS FEED...", font=F_COUNTRY, fill=MUTED)
            continue

        # Card header panel (taller so number never clips)
        header_h = 122
        draw.rounded_rectangle((x + 2, top + 2, x + card_w - 2, top + header_h),
                               radius=13, fill=PANEL2)
        draw_country_badge(draw, x + 20, top + 16, str(card.get("code") or "GL"))
        draw.text((x + 76, top + 22), str(card["country"]).upper()[:24], font=F_COUNTRY, fill=MUTED)

        # High-contrast phone number box dynamically sized to real glyph bounds
        number_text = str(card.get("number") or "Waiting for number...")[:26]
        num_bbox = draw.textbbox((0, 0), number_text, font=F_NUMBER)
        num_w = num_bbox[2] - num_bbox[0]
        num_h = num_bbox[3] - num_bbox[1]
        pad_x, pad_y = 18, 10
        box_x1 = x + 20
        box_y1 = top + 56
        box_x2 = min(x + card_w - 20, box_x1 + num_w + pad_x * 2)
        box_y2 = box_y1 + num_h + pad_y * 2
        draw.rounded_rectangle(
            (box_x1, box_y1, box_x2, box_y2),
            radius=10,
            fill=NUMBER_BG,
            outline=GREEN,
            width=2,
        )
        draw.text(
            (box_x1 + pad_x - num_bbox[0], box_y1 + pad_y - num_bbox[1]),
            number_text,
            font=F_NUMBER,
            fill=GREEN,
        )

        # Optional label to the right of the active number box
        if box_x2 + 24 < x + card_w - 160 and card.get("code"):
            draw.text(
                (box_x2 + 22, box_y1 + (box_y2 - box_y1) // 2 - 8),
                "ACTIVE PUBLIC NUMBER  •  LIVE",
                font=F_NUMBER_SUB,
                fill=AMBER,
            )

        draw.line((x + 14, top + header_h + 2, x + card_w - 14, top + header_h + 2), fill=LINE, width=1)
        draw.text((x + 20, top + header_h + 18), "LATEST INCOMING MESSAGES", font=F_SUB, fill=GREEN)

        y = top + header_h + 48
        messages = card.get("messages") or []
        if not messages:
            draw.text((x + 20, y + 10), status_note or "Waiting for incoming SMS messages…", font=F_BODY, fill=MUTED)
        for message in messages[:6]:
            if y + 50 > top + card_h - 18:
                break
            sender = ellipsize(draw, str(message.get("sender") or message.get("from") or "SMS"), F_SENDER, card_w - 220)
            ago = str(message.get("data_humans") or "")
            body = clean_message(message.get("text") or "")
            draw.text((x + 20, y), sender, font=F_SENDER, fill=WHITE)
            if ago:
                aw = draw.textbbox((0, 0), ago[:22], font=F_SMALL)[2]
                draw.text((x + card_w - 20 - aw, y + 3), ago[:22], font=F_SMALL, fill=MUTED)
            y += 26
            words, line = body.split(), ""
            for word in words:
                candidate = (line + " " + word).strip()
                if draw.textbbox((0, 0), candidate, font=F_BODY)[2] > card_w - 44:
                    draw.text((x + 20, y), line, font=F_BODY, fill=(185, 200, 222))
                    y += 21
                    line = word
                else:
                    line = candidate
                if y > top + card_h - 46:
                    break
            if line and y <= top + card_h - 46:
                draw.text((x + 20, y), line, font=F_BODY, fill=(185, 200, 222))
                y += 22
            y += 10
            if y > top + card_h - 32:
                break
            draw.line((x + 20, y, x + card_w - 20, y), fill=(35, 48, 67), width=1)
            y += 12

    draw.text((22, H - 27), "SHΞN ZERO  •  LIVE SMS STREAM OVERLAY", font=F_SMALL, fill=(102, 119, 144))
    draw.text((W - 210, H - 27), f"REFRESH {POLL_SECONDS}s", font=F_SMALL, fill=AMBER)
    return image


def choose_audio(audio_dir):
    if not audio_dir or not os.path.isdir(audio_dir):
        return None
    tracks = [str(p) for p in Path(audio_dir).glob("*") if p.suffix.lower() in
              (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg")]
    return random.choice(tracks) if tracks else None


def run_stream(rtmp_url, audio_dir, duration, page_url=PAGE_URL):
    cards = []
    status_note = ""
    try:
        first = scrape_page(page_url)
        if first:
            cards = [first]
            print(
                f"[SMS Overlay] Initial number={first['number']} country={first['country']} "
                f"messages={len(first['messages'])}",
                flush=True,
            )
        else:
            status_note = "Could not locate active phone number on source page; retrying…"
            print(f"[SMS Overlay] {status_note}", flush=True)
    except Exception as exc:
        status_note = f"Source unreachable ({type(exc).__name__}); retrying…"
        print(f"[SMS Overlay] Page scrape failed: {exc}", flush=True)

    if not cards:
        _, country_name, country_code, _ = detect_country(page_url)
        cards = [{
            "country_id": None,
            "country": country_name,
            "slug": "",
            "code": country_code,
            "number": "Connecting...",
            "messages": [],
            "last_time": dt.datetime.min,
        }]

    track = choose_audio(audio_dir)
    print(f"[SMS Overlay] Starting stream; cards={len(cards)}; audio={'on' if track else 'off'}.", flush=True)

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "info",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "1", "-i", "pipe:0"]
    if track:
        cmd += ["-re", "-stream_loop", "-1", "-i", track, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0", "-an"]
    cmd += ["-vf", "fps=15,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
            "-tune", "zerolatency", "-r", "15", "-g", "30", "-b:v", "1600k",
            "-maxrate", "1800k", "-bufsize", "3200k"]
    if track:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]
    cmd += ["-f", "flv", rtmp_url]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    start = time.monotonic()
    next_refresh = time.monotonic() + (POLL_SECONDS if cards[0].get("country_id") else RETRY_SECONDS)
    last_image = render(cards, dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S UTC"), status_note)
    try:
        while time.monotonic() - start < duration:
            now = time.monotonic()
            if now >= next_refresh:
                try:
                    fresh = scrape_page(page_url)
                    if fresh:
                        cards = [fresh]
                        status_note = ""
                        print(
                            f"[SMS Overlay] Refreshed number={fresh['number']} messages={len(fresh['messages'])}",
                            flush=True,
                        )
                        next_refresh = now + POLL_SECONDS
                    else:
                        status_note = "Waiting for active number; retrying…"
                        print("[SMS Overlay] Refresh returned no number; keeping previous card.", flush=True)
                        next_refresh = now + RETRY_SECONDS
                except Exception as exc:
                    print(f"[SMS Overlay] Refresh failed: {exc}", flush=True)
                    next_refresh = now + RETRY_SECONDS
                last_image = render(cards, dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S UTC"), status_note)
            try:
                proc.stdin.write(last_image.tobytes())
                proc.stdin.flush()
            except BrokenPipeError:
                raise RuntimeError("FFmpeg stopped accepting video frames")
            time.sleep(1)
        print("[SMS Overlay] Streaming window completed.", flush=True)
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rtmp-url", default="")
    parser.add_argument("--audio-dir", default="music")
    parser.add_argument("--duration-seconds", type=int, default=14400)
    parser.add_argument("--url", default=PAGE_URL, help="Web page to scrape for numbers and SMS list")
    parser.add_argument("--render-test", default="", help="Write a single rendered PNG preview and exit")
    args = parser.parse_args()

    if args.render_test:
        card = scrape_page(args.url)
        if not card:
            raise SystemExit("Failed to scrape active phone number for render test")
        img = render([card], dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S UTC"))
        img.save(args.render_test)
        print(f"PREVIEW_OK number={card['number']} country={card['country']} messages={len(card['messages'])} saved={args.render_test}")
        return

    if not args.rtmp_url.startswith(("rtmp://", "rtmps://")):
        raise SystemExit("RTMPS destination URL is invalid")
    run_stream(args.rtmp_url, args.audio_dir, args.duration_seconds, args.url)


if __name__ == "__main__":
    main()
