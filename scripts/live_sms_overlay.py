#!/usr/bin/env python3
"""Live four-country SMS overlay for Telegram RTMP.

Scrapes four active public virtual numbers and recent inbox messages from
onlinesim.io and renders a crisp 4-column 1280x720 broadcast overlay with
Tehran time in the header.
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

try:
    from zoneinfo import ZoneInfo
    TEHRAN_TZ = ZoneInfo("Asia/Tehran")
except Exception:
    TEHRAN_TZ = dt.timezone(dt.timedelta(hours=3, minutes=30))

from PIL import Image, ImageDraw, ImageFont

DEFAULT_URLS = [
    "https://onlinesim.io/free_numbers/united-kingdom",
    "https://onlinesim.io/free_numbers/netherlands",
    "https://onlinesim.io/free_numbers/spain",
    "https://onlinesim.io/free_numbers/sweden",
]
BACKUP_URLS = [
    "https://onlinesim.io/free_numbers/france",
    "https://onlinesim.io/free_numbers/poland",
]

W, H = 1280, 720
SLOTS = 4
POLL_SECONDS = 60
RETRY_SECONDS = 15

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
F_COUNTRY = font(13, True)
F_BADGE = font(12, True)
F_SENDER = font(14, True)
F_BODY = font(12)
F_SMALL = font(11)
F_CLOCK = font(13, True)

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


def tehran_now_str():
    return dt.datetime.now(TEHRAN_TZ).strftime("%H:%M:%S TEHRAN")


def strip_html(value):
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_number(value):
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
    first_sms_pos = raw.find('class="sms-item')
    header_slice = raw[:first_sms_pos] if first_sms_pos > 0 else raw

    ltr_spans = re.findall(
        r'unicode-bidi:isolate[^>]*>\s*(\+\d[\d\s\-]{7,17})\s*<',
        header_slice,
    )
    if ltr_spans:
        num = normalize_number(ltr_spans[-1])
        if num:
            return num

    before_matches = [normalize_number(m) for m in re.findall(pattern, header_slice)]
    before_matches = [m for m in before_matches if len(re.sub(r"\D", "", m)) >= 9]
    if before_matches:
        return before_matches[-1]

    all_matches = [normalize_number(m) for m in re.findall(pattern, raw)]
    if not all_matches:
        all_matches = [normalize_number(m) for m in re.findall(r"\+\d{1,3}\s?\d[\d\s\-]{7,15}", raw)]
    all_matches = [m for m in all_matches if 9 <= len(re.sub(r"\D", "", m)) <= 15]
    if all_matches:
        return all_matches[0]
    return ""


def scrape_page(url):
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
    active_number = extract_active_number(raw, pattern)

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
        "country_id": slug,
        "country": country_name,
        "slug": slug,
        "code": country_code,
        "url": url,
        "number": active_number,
        "messages": messages[:6],
        "last_time": dt.datetime.now(dt.timezone.utc),
    }


def fetch_four_cards(primary_urls, previous_cards=None):
    """Fetch 4 distinct country cards, falling back to backups or previous card."""
    prev_by_url = {c.get("url"): c for c in (previous_cards or []) if c and c.get("url")}
    pool = list(dict.fromkeys(list(primary_urls) + BACKUP_URLS))
    cards = []
    used_slugs = set()

    # Try primary URLs first so column order stays consistent
    for url in primary_urls[:SLOTS]:
        slug, country_name, country_code, _ = detect_country(url)
        try:
            card = scrape_page(url)
            if card:
                cards.append(card)
                used_slugs.add(card["slug"])
                continue
        except Exception as exc:
            print(f"[SMS Overlay] Scrape failed for {slug}: {exc}", flush=True)

        # Keep previous valid card for this country if available
        if url in prev_by_url:
            cards.append(prev_by_url[url])
            used_slugs.add(slug)
        else:
            cards.append(None)

    # Fill any empty slots from backups
    for i in range(len(cards)):
        if cards[i] is not None:
            continue
        for b_url in pool:
            b_slug, _, _, _ = detect_country(b_url)
            if b_slug in used_slugs:
                continue
            try:
                card = scrape_page(b_url)
                if card:
                    cards[i] = card
                    used_slugs.add(card["slug"])
                    break
            except Exception as exc:
                print(f"[SMS Overlay] Backup scrape failed for {b_slug}: {exc}", flush=True)

    while len(cards) < SLOTS:
        cards.append(None)
    return cards[:SLOTS]


def clean_message(value):
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"https?://\S+", "[link]", text, flags=re.I)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[email]", text, flags=re.I)
    return text[:180]


def short_ago(value):
    s = str(value or "").strip().lower()
    s = s.replace("seconds ago", "s ago").replace("second ago", "s ago")
    s = s.replace("minutes ago", "m ago").replace("minute ago", "m ago")
    s = s.replace("hours ago", "h ago").replace("hour ago", "h ago")
    s = s.replace("days ago", "d ago").replace("day ago", "d ago")
    return s[:14]


def ellipsize(draw, text, fnt, max_width):
    original = str(text)
    if draw.textbbox((0, 0), original, font=fnt)[2] <= max_width:
        return original
    trimmed = original
    while trimmed and draw.textbbox((0, 0), trimmed + "…", font=fnt)[2] > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + "…") if trimmed else ""


def fit_font(draw, text, max_width, start_size=19, min_size=13, bold=True):
    for size in range(start_size, min_size - 1, -1):
        fnt = font(size, bold)
        bbox = draw.textbbox((0, 0), text, font=fnt)
        if (bbox[2] - bbox[0]) <= max_width:
            return fnt
    return font(min_size, bold)


def draw_country_badge(draw, x, y, code):
    w, h = 34, 22
    if code == "GB":
        draw.rectangle((x, y, x + w, y + h), fill=(1, 33, 105))
        draw.line((x, y, x + w, y + h), fill=(255, 255, 255), width=4)
        draw.line((x + w, y, x, y + h), fill=(255, 255, 255), width=4)
        draw.line((x, y, x + w, y + h), fill=(200, 16, 46), width=2)
        draw.line((x + w, y, x, y + h), fill=(200, 16, 46), width=2)
        draw.rectangle((x, y + h // 2 - 3, x + w, y + h // 2 + 3), fill=(255, 255, 255))
        draw.rectangle((x + w // 2 - 3, y, x + w // 2 + 3, y + h), fill=(255, 255, 255))
        draw.rectangle((x, y + h // 2 - 1, x + w, y + h // 2 + 1), fill=(200, 16, 46))
        draw.rectangle((x + w // 2 - 1, y, x + w // 2 + 1, y + h), fill=(200, 16, 46))
    elif code == "NL":
        draw.rectangle((x, y, x + w, y + 7), fill=(174, 28, 40))
        draw.rectangle((x, y + 7, x + w, y + 15), fill=(255, 255, 255))
        draw.rectangle((x, y + 15, x + w, y + h), fill=(33, 70, 139))
    elif code == "ES":
        draw.rectangle((x, y, x + w, y + 5), fill=(170, 21, 27))
        draw.rectangle((x, y + 5, x + w, y + 17), fill=(241, 191, 0))
        draw.rectangle((x, y + 17, x + w, y + h), fill=(170, 21, 27))
    elif code == "SE":
        draw.rectangle((x, y, x + w, y + h), fill=(0, 106, 167))
        draw.rectangle((x + 10, y, x + 15, y + h), fill=(254, 204, 0))
        draw.rectangle((x, y + 9, x + w, y + 13), fill=(254, 204, 0))
    elif code == "FR":
        draw.rectangle((x, y, x + 11, y + h), fill=(0, 35, 149))
        draw.rectangle((x + 11, y, x + 23, y + h), fill=(255, 255, 255))
        draw.rectangle((x + 23, y, x + w, y + h), fill=(237, 41, 57))
    elif code == "PL":
        draw.rectangle((x, y, x + w, y + h // 2), fill=(255, 255, 255))
        draw.rectangle((x, y + h // 2, x + w, y + h), fill=(220, 20, 60))
    elif code == "DE":
        draw.rectangle((x, y, x + w, y + 7), fill=(20, 20, 20))
        draw.rectangle((x, y + 7, x + w, y + 15), fill=(221, 0, 0))
        draw.rectangle((x, y + 15, x + w, y + h), fill=(255, 206, 0))
    else:
        draw.rectangle((x, y, x + w, y + h), fill=(38, 54, 80))
        bbox = draw.textbbox((0, 0), code[:2], font=F_BADGE)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((x + (w - tw) // 2 - bbox[0], y + (h - th) // 2 - bbox[1]), code[:2], font=F_BADGE, fill=WHITE)
    draw.rectangle((x, y, x + w, y + h), outline=(110, 132, 165), width=1)


def render(cards, updated_tehran):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    # Top header bar
    draw.rounded_rectangle((18, 16, W - 18, 80), radius=15, fill=PANEL, outline=LINE, width=2)
    draw.rounded_rectangle((36, 29, 74, 67), radius=10, fill=ACCENT)
    logo_bbox = draw.textbbox((0, 0), "S", font=font(24, True))
    draw.text(
        (36 + (38 - (logo_bbox[2] - logo_bbox[0])) // 2 - logo_bbox[0],
         29 + (38 - (logo_bbox[3] - logo_bbox[1])) // 2 - logo_bbox[1]),
        "S",
        font=font(24, True),
        fill=WHITE,
    )
    draw.text((90, 25), "SHΞN™ ZERO", font=F_TITLE, fill=WHITE)
    draw.text((92, 56), "PUBLIC SMS MONITOR  /  4-COUNTRY LIVE FEED", font=F_SUB, fill=MUTED)

    # Right-aligned LIVE badge + Tehran clock
    clock_bbox = draw.textbbox((0, 0), updated_tehran, font=F_CLOCK)
    clock_w = clock_bbox[2] - clock_bbox[0]
    clock_x = W - 38 - clock_w
    draw.text((clock_x, 41), updated_tehran, font=F_CLOCK, fill=WHITE)
    live_text_x = clock_x - 56
    draw.ellipse((live_text_x - 16, 43, live_text_x - 6, 53), fill=RED)
    draw.text((live_text_x, 41), "LIVE", font=F_SUB, fill=(255, 130, 145))

    gap, left, top = 12, 18, 96
    card_w = (W - 2 * left - (SLOTS - 1) * gap) // SLOTS
    card_h = H - top - 40

    for index in range(SLOTS):
        x = left + index * (card_w + gap)
        card = cards[index] if index < len(cards) else None
        draw.rounded_rectangle((x, top, x + card_w, top + card_h), radius=14,
                               fill=PANEL, outline=LINE, width=2)
        if not card:
            draw.text((x + 18, top + 28), "WAITING FOR DATA", font=F_COUNTRY, fill=MUTED)
            continue

        # Card header panel
        header_h = 98
        draw.rounded_rectangle((x + 2, top + 2, x + card_w - 2, top + header_h),
                               radius=12, fill=PANEL2)
        draw_country_badge(draw, x + 14, top + 14, str(card.get("code") or "GL"))
        country_label = ellipsize(draw, str(card["country"]).upper(), F_COUNTRY, card_w - 68)
        draw.text((x + 56, top + 18), country_label, font=F_COUNTRY, fill=MUTED)

        # High-contrast phone number pill auto-fitted to column width
        number_text = str(card.get("number") or "N/A")
        box_x1, box_x2 = x + 12, x + card_w - 12
        box_y1, box_y2 = top + 46, top + 86
        draw.rounded_rectangle((box_x1, box_y1, box_x2, box_y2), radius=8,
                               fill=NUMBER_BG, outline=GREEN, width=2)
        num_font = fit_font(draw, number_text, (box_x2 - box_x1) - 16, start_size=19, min_size=13, bold=True)
        num_bbox = draw.textbbox((0, 0), number_text, font=num_font)
        tw, th = num_bbox[2] - num_bbox[0], num_bbox[3] - num_bbox[1]
        draw.text(
            (box_x1 + ((box_x2 - box_x1) - tw) // 2 - num_bbox[0],
             box_y1 + ((box_y2 - box_y1) - th) // 2 - num_bbox[1]),
            number_text,
            font=num_font,
            fill=GREEN,
        )

        draw.line((x + 12, top + header_h + 2, x + card_w - 12, top + header_h + 2), fill=LINE, width=1)
        draw.text((x + 14, top + header_h + 14), "LATEST MESSAGES", font=F_SUB, fill=GREEN)

        y = top + header_h + 40
        messages = card.get("messages") or []
        if not messages:
            draw.text((x + 14, y + 6), "No recent messages", font=F_BODY, fill=MUTED)
            continue

        for message in messages[:6]:
            if y + 48 > top + card_h - 14:
                break
            ago = short_ago(message.get("data_humans") or "")
            aw = draw.textbbox((0, 0), ago, font=F_SMALL)[2] if ago else 0
            sender = ellipsize(
                draw,
                str(message.get("sender") or message.get("from") or "SMS"),
                F_SENDER,
                card_w - 36 - aw,
            )
            draw.text((x + 14, y), sender, font=F_SENDER, fill=WHITE)
            if ago:
                draw.text((x + card_w - 14 - aw, y + 2), ago, font=F_SMALL, fill=MUTED)
            y += 21

            body = clean_message(message.get("text") or "")
            words, line = body.split(), ""
            lines_drawn = 0
            for word in words:
                candidate = (line + " " + word).strip()
                if draw.textbbox((0, 0), candidate, font=F_BODY)[2] > card_w - 28:
                    draw.text((x + 14, y), ellipsize(draw, line, F_BODY, card_w - 28), font=F_BODY, fill=(185, 200, 222))
                    y += 17
                    lines_drawn += 1
                    line = word
                    if lines_drawn >= 3 or y + 18 > top + card_h - 14:
                        break
                else:
                    line = candidate
            if line and lines_drawn < 3 and y + 18 <= top + card_h - 14:
                draw.text((x + 14, y), ellipsize(draw, line, F_BODY, card_w - 28), font=F_BODY, fill=(185, 200, 222))
                y += 18
            y += 8
            if y + 10 > top + card_h - 14:
                break
            draw.line((x + 14, y, x + card_w - 14, y), fill=(35, 48, 67), width=1)
            y += 10

    draw.text((20, H - 25), "SHΞN ZERO  •  4-COUNTRY SMS OVERLAY", font=F_SMALL, fill=(102, 119, 144))
    right_note = f"REFRESH {POLL_SECONDS}s  •  IRST (UTC+3:30)"
    rw = draw.textbbox((0, 0), right_note, font=F_SMALL)[2]
    draw.text((W - 20 - rw, H - 25), right_note, font=F_SMALL, fill=AMBER)
    return image


def choose_audio(audio_dir):
    if not audio_dir or not os.path.isdir(audio_dir):
        return None
    tracks = [str(p) for p in Path(audio_dir).glob("*") if p.suffix.lower() in
              (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg")]
    return random.choice(tracks) if tracks else None


def run_stream(rtmp_url, audio_dir, duration, urls):
    cards = fetch_four_cards(urls)
    ok_count = sum(1 for c in cards if c)
    print(
        f"[SMS Overlay] Initial fetch: {ok_count}/{SLOTS} cards active: "
        + ", ".join(f"{c['code']}={c['number']}" if c else "EMPTY" for c in cards),
        flush=True,
    )

    track = choose_audio(audio_dir)
    print(f"[SMS Overlay] Starting stream; audio={'on' if track else 'off'}.", flush=True)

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
    next_refresh = start + (POLL_SECONDS if ok_count == SLOTS else RETRY_SECONDS)
    last_image = render(cards, tehran_now_str())
    last_clock_sec = ""
    try:
        while time.monotonic() - start < duration:
            now = time.monotonic()
            clock_str = tehran_now_str()
            if now >= next_refresh:
                cards = fetch_four_cards(urls, previous_cards=cards)
                ok_count = sum(1 for c in cards if c)
                print(
                    f"[SMS Overlay] Refreshed {ok_count}/{SLOTS}: "
                    + ", ".join(f"{c['code']}={c['number']}" if c else "EMPTY" for c in cards),
                    flush=True,
                )
                last_image = render(cards, clock_str)
                last_clock_sec = clock_str
                next_refresh = now + (POLL_SECONDS if ok_count > 0 else RETRY_SECONDS)
            elif clock_str != last_clock_sec:
                # Keep Tehran clock ticking live every second
                last_image = render(cards, clock_str)
                last_clock_sec = clock_str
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


def parse_urls(raw_urls):
    if not raw_urls:
        return list(DEFAULT_URLS)
    parsed = [u.strip() for u in str(raw_urls).split(",") if u.strip().startswith("http")]
    if not parsed:
        return list(DEFAULT_URLS)
    # Pad up to 4 with default countries if fewer were provided
    for d in DEFAULT_URLS:
        if len(parsed) >= SLOTS:
            break
        if d not in parsed:
            parsed.append(d)
    return parsed[:SLOTS]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rtmp-url", default="")
    parser.add_argument("--audio-dir", default="music")
    parser.add_argument("--duration-seconds", type=int, default=14400)
    parser.add_argument("--url", default="", help="Comma-separated onlinesim.io country URLs (up to 4)")
    parser.add_argument("--render-test", default="", help="Write a single rendered PNG preview and exit")
    args = parser.parse_args()

    urls = parse_urls(args.url)
    if args.render_test:
        cards = fetch_four_cards(urls)
        ok_count = sum(1 for c in cards if c)
        if ok_count == 0:
            raise SystemExit("Failed to scrape any active phone number for render test")
        img = render(cards, tehran_now_str())
        img.save(args.render_test)
        summary = ", ".join(f"{c['code']}={c['number']}" if c else "EMPTY" for c in cards)
        print(f"PREVIEW_OK ({ok_count}/4): {summary} saved={args.render_test}")
        return

    if not args.rtmp_url.startswith(("rtmp://", "rtmps://")):
        raise SystemExit("RTMPS destination URL is invalid")
    run_stream(args.rtmp_url, args.audio_dir, args.duration_seconds, urls)


if __name__ == "__main__":
    main()
