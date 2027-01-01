#!/usr/bin/env python3
"""Live 4-country 1080p Full-HD SMS overlay for Telegram RTMP.

Scrapes live unmasked public SMS inboxes from smstome.com (with full OTP codes
and links preserved) and renders a sharp 1920x1080 4-column dashboard with a
live Tehran clock and highlighted verification codes.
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
    "https://smstome.com/country/finland",
    "https://smstome.com/country/netherlands",
    "https://smstome.com/country/sweden",
    "https://smstome.com/country/slovenia",
]
BACKUP_URLS = [
    "https://smstome.com/country/belgium",
    "https://smstome.com/country/poland",
]

W, H = 1920, 1080
SLOTS = 4
POLL_SECONDS = 60
RETRY_SECONDS = 15

BG = (7, 11, 19)
PANEL = (15, 23, 37)
PANEL2 = (22, 34, 52)
NUMBER_BG = (7, 16, 28)
LINE = (44, 62, 88)
DIVIDER = (36, 51, 74)
WHITE = (244, 248, 255)
BODY_TEXT = (220, 232, 248)
MUTED = (150, 168, 196)
GREEN = (98, 236, 196)
CODE_GOLD = (255, 214, 92)
AMBER = (248, 198, 104)
RED = (255, 84, 108)
ACCENT = (104, 83, 224)

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ]
    for name in candidates:
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()


F_LOGO = font(34, True)
F_TITLE = font(38, True)
F_SUB = font(17, True)
F_CLOCK = font(21, True)
F_LIVE = font(17, True)
F_COUNTRY = font(20, True)
F_BADGE = font(16, True)
F_SEC = font(15, True)
F_SENDER = font(20, True)
F_AGO = font(15, False)
F_BODY = font(18, False)
F_BODY_BOLD = font(19, True)
F_FOOTER = font(16, True)

COUNTRY_META = {
    "finland": ("Finland", "FI", "358"),
    "netherlands": ("Netherlands", "NL", "31"),
    "sweden": ("Sweden", "SE", "46"),
    "belgium": ("Belgium", "BE", "32"),
    "slovenia": ("Slovenia", "SI", "386"),
    "poland": ("Poland", "PL", "48"),
    "united-kingdom": ("United Kingdom", "GB", "44"),
    "uk": ("United Kingdom", "GB", "44"),
    "germany": ("Germany", "DE", "49"),
    "france": ("France", "FR", "33"),
    "spain": ("Spain", "ES", "34"),
    "italy": ("Italy", "IT", "39"),
    "united-states": ("United States", "US", "1"),
    "canada": ("Canada", "CA", "1"),
}

# Match common OTP code tokens for high-visibility gold highlighting
OTP_TOKEN_RE = re.compile(r"^(?:[A-Z]-)?\d{3,4}-\d{3,4}$|^(?:[A-Z]-)?\d{4,8}$")


def tehran_now_str():
    return dt.datetime.now(TEHRAN_TZ).strftime("%H:%M:%S TEHRAN")


def strip_html(value):
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def format_phone_digits(digits):
    d = re.sub(r"\D", "", str(digits or ""))
    if not d:
        return ""
    if d.startswith("358") and len(d) >= 11:
        return f"+358 {d[3:6]} {d[6:9]} {d[9:]}"
    if d.startswith("31") and len(d) >= 10:
        return f"+31 {d[2:5]} {d[5:8]} {d[8:]}"
    if d.startswith("46") and len(d) >= 10:
        return f"+46 {d[2:4]} {d[4:7]} {d[7:]}"
    if d.startswith("44") and len(d) >= 11:
        return f"+44 {d[2:6]} {d[6:]}"
    if d.startswith("386") and len(d) >= 10:
        return f"+386 {d[3:5]} {d[5:8]} {d[8:]}"
    if d.startswith("48") and len(d) >= 10:
        return f"+48 {d[2:5]} {d[5:8]} {d[8:]}"
    if d.startswith("32") and len(d) >= 10:
        return f"+32 {d[2:5]} {d[5:8]} {d[8:]}"
    if d.startswith("34") and len(d) >= 10:
        return f"+34 {d[2:5]} {d[5:8]} {d[8:]}"
    return "+" + d


def detect_country(url):
    slug = url.rstrip("/").split("/")[-1].lower().replace("_", "-")
    if slug in COUNTRY_META:
        name, code, _ = COUNTRY_META[slug]
        return slug, name, code
    pretty = slug.replace("-", " ").title() or "International"
    return slug, pretty, (slug[:2].upper() if len(slug) >= 2 else "GL")


def fetch_html(url, timeout=18):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8", "ignore")


def clean_sms_text(value):
    # Preserve full OTP codes, verification tokens, and URLs untouched!
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    # DejaVuSans does not include CJK glyphs; replace them to avoid blank tofu boxes
    text = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef【】]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:220]


def scrape_smstome_country(country_url):
    """Fetch the freshest active number and its full unmasked SMS messages from smstome.com."""
    slug, country_name, country_code = detect_country(country_url)
    list_html = fetch_html(country_url)

    phone_links = list(dict.fromkeys(
        re.findall(r'href=["\']([^"\']*phone/\d+/sms/\d+)["\']', list_html)
    ))
    if not phone_links:
        return None

    # Inspect the newest listed number (or fall through if one has 0 messages)
    for rel_link in phone_links[:4]:
        inbox_url = rel_link if rel_link.startswith("http") else f"https://smstome.com{rel_link}"
        m_num = re.search(r"/phone/(\d+)/", inbox_url)
        raw_digits = m_num.group(1) if m_num else ""
        if not raw_digits:
            continue

        inbox_html = fetch_html(inbox_url)
        rows = re.findall(r"<tr[^>]*>.*?</tr>", inbox_html, re.S)
        messages = []
        for r in rows[1:]:
            tds = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
            if len(tds) < 3:
                continue
            sender = strip_html(tds[0]) or "SMS"
            ago = strip_html(tds[1]) or ""
            body = clean_sms_text(strip_html(tds[2]))
            if not body:
                continue
            # Skip entries where masking stars exist if alternatives are present
            messages.append({
                "sender": sender,
                "data_humans": ago,
                "text": body,
            })

        if messages:
            return {
                "country_id": slug,
                "country": country_name,
                "slug": slug,
                "code": country_code,
                "url": country_url,
                "inbox_url": inbox_url,
                "number": format_phone_digits(raw_digits),
                "messages": messages[:6],
                "last_time": dt.datetime.now(dt.timezone.utc),
            }

    return None


def scrape_onlinesim_country(country_url):
    """Fallback scraper if a custom onlinesim.io URL is passed explicitly."""
    slug, country_name, country_code = detect_country(country_url)
    raw = fetch_html(country_url)
    first_sms_pos = raw.find('class="sms-item')
    header_slice = raw[:first_sms_pos] if first_sms_pos > 0 else raw
    ltr_spans = re.findall(r'unicode-bidi:isolate[^>]*>\s*(\+\d[\d\s\-]{7,17})\s*<', header_slice)
    active_number = re.sub(r"\s+", " ", ltr_spans[-1]).strip() if ltr_spans else ""
    if not active_number:
        matches = re.findall(r"\+\d[\d\s\-]{8,16}", header_slice)
        active_number = re.sub(r"\s+", " ", matches[-1]).strip() if matches else ""
    if not active_number:
        return None

    messages = []
    for article in re.findall(r'<article[^>]*class="[^"]*sms-item[^"]*"[^>]*>.*?</article>', raw, re.S):
        hm = re.search(r"<header[^>]*>(.*?)</header>", article, re.S)
        hh = hm.group(1) if hm else article
        sender = re.search(r"<span>([^<]{1,35})</span>", hh)
        ago = re.search(r'<div[^>]*class="[^"]*ms-auto[^"]*"[^>]*>([^<]+)</div>', hh, re.I)
        body = re.search(r'<div[^>]*class="body[^"]*"[^>]*>\s*<div[^>]*class="[^"]*mb-4[^"]*"[^>]*>(.*?)</div>', article, re.S)
        txt = clean_sms_text(strip_html(body.group(1))) if body else ""
        if txt:
            messages.append({
                "sender": strip_html(sender.group(1)) if sender else "SMS",
                "data_humans": strip_html(ago.group(1)) if ago else "",
                "text": txt,
            })

    return {
        "country_id": slug,
        "country": country_name,
        "slug": slug,
        "code": country_code,
        "url": country_url,
        "number": active_number,
        "messages": messages[:6],
        "last_time": dt.datetime.now(dt.timezone.utc),
    }


def scrape_country(url):
    if "smstome.com" in url:
        return scrape_smstome_country(url)
    return scrape_onlinesim_country(url)


def fetch_four_cards(primary_urls, previous_cards=None):
    prev_by_url = {c.get("url"): c for c in (previous_cards or []) if c and c.get("url")}
    pool = list(dict.fromkeys(list(primary_urls) + BACKUP_URLS))
    cards = []
    used_slugs = set()

    for url in primary_urls[:SLOTS]:
        slug, _, _ = detect_country(url)
        try:
            card = scrape_country(url)
            if card:
                cards.append(card)
                used_slugs.add(card["slug"])
                continue
        except Exception as exc:
            print(f"[SMS Overlay] Scrape failed for {slug}: {exc}", flush=True)

        if url in prev_by_url:
            cards.append(prev_by_url[url])
            used_slugs.add(slug)
        else:
            cards.append(None)

    for i in range(len(cards)):
        if cards[i] is not None:
            continue
        for b_url in pool:
            b_slug, _, _ = detect_country(b_url)
            if b_slug in used_slugs:
                continue
            try:
                card = scrape_country(b_url)
                if card:
                    cards[i] = card
                    used_slugs.add(card["slug"])
                    break
            except Exception as exc:
                print(f"[SMS Overlay] Backup scrape failed for {b_slug}: {exc}", flush=True)

    while len(cards) < SLOTS:
        cards.append(None)
    return cards[:SLOTS]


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


def fit_font(draw, text, max_width, start_size=30, min_size=19, bold=True):
    for size in range(start_size, min_size - 1, -1):
        fnt = font(size, bold)
        bbox = draw.textbbox((0, 0), text, font=fnt)
        if (bbox[2] - bbox[0]) <= max_width:
            return fnt
    return font(min_size, bold)


def draw_country_badge(draw, x, y, code):
    w, h = 48, 32
    if code == "FI":
        draw.rectangle((x, y, x + w, y + h), fill=(255, 255, 255))
        draw.rectangle((x + 13, y, x + 21, y + h), fill=(0, 53, 128))
        draw.rectangle((x, y + 12, x + w, y + 20), fill=(0, 53, 128))
    elif code == "NL":
        draw.rectangle((x, y, x + w, y + 11), fill=(174, 28, 40))
        draw.rectangle((x, y + 11, x + w, y + 21), fill=(255, 255, 255))
        draw.rectangle((x, y + 21, x + w, y + h), fill=(33, 70, 139))
    elif code == "SE":
        draw.rectangle((x, y, x + w, y + h), fill=(0, 106, 167))
        draw.rectangle((x + 14, y, x + 21, y + h), fill=(254, 204, 0))
        draw.rectangle((x, y + 12, x + w, y + 19), fill=(254, 204, 0))
    elif code == "BE":
        draw.rectangle((x, y, x + 16, y + h), fill=(15, 15, 15))
        draw.rectangle((x + 16, y, x + 32, y + h), fill=(253, 218, 36))
        draw.rectangle((x + 32, y, x + w, y + h), fill=(239, 51, 64))
    elif code == "SI":
        draw.rectangle((x, y, x + w, y + 11), fill=(255, 255, 255))
        draw.rectangle((x, y + 11, x + w, y + 21), fill=(0, 92, 169))
        draw.rectangle((x, y + 21, x + w, y + h), fill=(237, 28, 36))
    elif code == "PL":
        draw.rectangle((x, y, x + w, y + h // 2), fill=(255, 255, 255))
        draw.rectangle((x, y + h // 2, x + w, y + h), fill=(220, 20, 60))
    elif code == "GB":
        draw.rectangle((x, y, x + w, y + h), fill=(1, 33, 105))
        draw.line((x, y, x + w, y + h), fill=(255, 255, 255), width=6)
        draw.line((x + w, y, x, y + h), fill=(255, 255, 255), width=6)
        draw.line((x, y, x + w, y + h), fill=(200, 16, 46), width=2)
        draw.line((x + w, y, x, y + h), fill=(200, 16, 46), width=2)
        draw.rectangle((x, y + h // 2 - 4, x + w, y + h // 2 + 4), fill=(255, 255, 255))
        draw.rectangle((x + w // 2 - 4, y, x + w // 2 + 4, y + h), fill=(255, 255, 255))
        draw.rectangle((x, y + h // 2 - 2, x + w, y + h // 2 + 2), fill=(200, 16, 46))
        draw.rectangle((x + w // 2 - 2, y, x + w // 2 + 2, y + h), fill=(200, 16, 46))
    elif code == "ES":
        draw.rectangle((x, y, x + w, y + 8), fill=(170, 21, 27))
        draw.rectangle((x, y + 8, x + w, y + 24), fill=(241, 191, 0))
        draw.rectangle((x, y + 24, x + w, y + h), fill=(170, 21, 27))
    else:
        draw.rectangle((x, y, x + w, y + h), fill=(38, 54, 80))
        bbox = draw.textbbox((0, 0), code[:2], font=F_BADGE)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((x + (w - tw) // 2 - bbox[0], y + (h - th) // 2 - bbox[1]), code[:2], font=F_BADGE, fill=WHITE)
    draw.rectangle((x, y, x + w, y + h), outline=(120, 145, 180), width=1)


def is_otp_word(word):
    clean = word.strip(".,:;()[]\"'!?。，：；")
    return bool(OTP_TOKEN_RE.match(clean))


def wrap_words(draw, text, max_width, fnt, max_lines=3):
    words = text.split()
    lines = []
    current = []
    for word in words:
        candidate = " ".join(current + [word])
        if draw.textbbox((0, 0), candidate, font=fnt)[2] <= max_width:
            current.append(word)
        else:
            if current:
                lines.append(current)
                if len(lines) >= max_lines:
                    return lines
            # Truncate single ultra-long token (e.g. long URL) cleanly
            if draw.textbbox((0, 0), word, font=fnt)[2] > max_width:
                word = ellipsize(draw, word, fnt, max_width)
            current = [word]
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def draw_highlighted_line(draw, x, y, words, max_width):
    cx = x
    space_w = draw.textbbox((0, 0), " ", font=F_BODY)[2]
    for i, word in enumerate(words):
        highlight = is_otp_word(word)
        fnt = F_BODY_BOLD if highlight else F_BODY
        color = CODE_GOLD if highlight else BODY_TEXT
        w_px = draw.textbbox((0, 0), word, font=fnt)[2]
        if cx + w_px > x + max_width and i > 0:
            break
        draw.text((cx, y - (1 if highlight else 0)), word, font=fnt, fill=color)
        cx += w_px + space_w


def render(cards, updated_tehran):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    # Top header bar
    draw.rounded_rectangle((24, 20, W - 24, 114), radius=20, fill=PANEL, outline=LINE, width=2)
    draw.rounded_rectangle((46, 39, 100, 93), radius=14, fill=ACCENT)
    logo_bbox = draw.textbbox((0, 0), "S", font=F_LOGO)
    draw.text(
        (46 + (54 - (logo_bbox[2] - logo_bbox[0])) // 2 - logo_bbox[0],
         39 + (54 - (logo_bbox[3] - logo_bbox[1])) // 2 - logo_bbox[1]),
        "S",
        font=F_LOGO,
        fill=WHITE,
    )
    draw.text((122, 34), "SHΞN™ ZERO", font=F_TITLE, fill=WHITE)
    draw.text((124, 80), "PUBLIC SMS MONITOR  /  4-COUNTRY UNMASKED OTP FEED", font=F_SUB, fill=MUTED)

    # Right-aligned LIVE badge + Tehran clock
    clock_bbox = draw.textbbox((0, 0), updated_tehran, font=F_CLOCK)
    clock_w = clock_bbox[2] - clock_bbox[0]
    clock_x = W - 52 - clock_w
    draw.text((clock_x, 54), updated_tehran, font=F_CLOCK, fill=WHITE)
    live_text_x = clock_x - 84
    draw.ellipse((live_text_x - 22, 58, live_text_x - 8, 72), fill=RED)
    draw.text((live_text_x, 56), "LIVE", font=F_LIVE, fill=(255, 126, 142))

    gap, left, top = 18, 24, 134
    card_w = (W - 2 * left - (SLOTS - 1) * gap) // SLOTS
    card_h = H - top - 58

    for index in range(SLOTS):
        x = left + index * (card_w + gap)
        card = cards[index] if index < len(cards) else None
        draw.rounded_rectangle((x, top, x + card_w, top + card_h), radius=18,
                               fill=PANEL, outline=LINE, width=2)
        if not card:
            draw.text((x + 26, top + 40), "WAITING FOR DATA", font=F_COUNTRY, fill=MUTED)
            continue

        # Card header panel
        header_h = 144
        draw.rounded_rectangle((x + 2, top + 2, x + card_w - 2, top + header_h),
                               radius=16, fill=PANEL2)
        draw_country_badge(draw, x + 22, top + 20, str(card.get("code") or "GL"))
        country_label = ellipsize(draw, str(card["country"]).upper(), F_COUNTRY, card_w - 94)
        draw.text((x + 84, top + 25), country_label, font=F_COUNTRY, fill=WHITE)

        # Phone number pill auto-fitted sharply inside column
        number_text = str(card.get("number") or "N/A")
        box_x1, box_x2 = x + 18, x + card_w - 18
        box_y1, box_y2 = top + 68, top + 126
        draw.rounded_rectangle((box_x1, box_y1, box_x2, box_y2), radius=12,
                               fill=NUMBER_BG, outline=GREEN, width=3)
        num_font = fit_font(draw, number_text, (box_x2 - box_x1) - 24, start_size=30, min_size=19, bold=True)
        num_bbox = draw.textbbox((0, 0), number_text, font=num_font)
        tw, th = num_bbox[2] - num_bbox[0], num_bbox[3] - num_bbox[1]
        draw.text(
            (box_x1 + ((box_x2 - box_x1) - tw) // 2 - num_bbox[0],
             box_y1 + ((box_y2 - box_y1) - th) // 2 - num_bbox[1]),
            number_text,
            font=num_font,
            fill=GREEN,
        )

        draw.line((x + 18, top + header_h + 2, x + card_w - 18, top + header_h + 2), fill=LINE, width=2)
        draw.text((x + 22, top + header_h + 20), "LATEST INCOMING SMS", font=F_SEC, fill=GREEN)

        y = top + header_h + 56
        messages = card.get("messages") or []
        if not messages:
            draw.text((x + 22, y + 10), "No recent messages", font=F_BODY, fill=MUTED)
            continue

        content_w = card_w - 44
        for message in messages[:5]:
            if y + 76 > top + card_h - 18:
                break
            ago = short_ago(message.get("data_humans") or "")
            aw = draw.textbbox((0, 0), ago, font=F_AGO)[2] if ago else 0
            sender = ellipsize(
                draw,
                str(message.get("sender") or message.get("from") or "SMS"),
                F_SENDER,
                content_w - aw - 12,
            )
            draw.text((x + 22, y), sender, font=F_SENDER, fill=WHITE)
            if ago:
                draw.text((x + card_w - 22 - aw, y + 4), ago, font=F_AGO, fill=MUTED)
            y += 31

            body = clean_sms_text(message.get("text") or "")
            lines = wrap_words(draw, body, content_w, F_BODY, max_lines=3)
            for words in lines:
                if y + 26 > top + card_h - 18:
                    break
                draw_highlighted_line(draw, x + 22, y, words, content_w)
                y += 26
            y += 14
            if y + 14 > top + card_h - 18:
                break
            draw.line((x + 22, y, x + card_w - 22, y), fill=DIVIDER, width=2)
            y += 16

    draw.text((28, H - 38), "SHΞN ZERO  •  FULL UNMASKED PUBLIC OTP STREAM", font=F_FOOTER, fill=(118, 138, 168))
    right_note = f"1080p HD  •  REFRESH {POLL_SECONDS}s  •  IRST (UTC+3:30)"
    rw = draw.textbbox((0, 0), right_note, font=F_FOOTER)[2]
    draw.text((W - 28 - rw, H - 38), right_note, font=F_FOOTER, fill=AMBER)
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
    print(f"[SMS Overlay] Starting 720p stream; audio={'on' if track else 'off'}.", flush=True)

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "info",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "1", "-i", "pipe:0"]
    if track:
        cmd += ["-re", "-stream_loop", "-1", "-i", track, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0", "-an"]
    cmd += [
        "-vf", "fps=5,scale=1280:720,format=yuv420p",
        "-c:v", "libx264",
        "-preset", "superfast",
        "-tune", "stillimage",
        "-profile:v", "high",
        "-level", "4.1",
        "-bf", "0",
        "-r", "5",
        "-g", "10",
        "-keyint_min", "10",
        "-crf", "23",
        "-maxrate", "1500k",
        "-bufsize", "3000k",
    ]
    if track:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2"]
    cmd += ["-f", "flv", rtmp_url]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    start = time.monotonic()
    restart_count = 0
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
                last_image = render(cards, clock_str)
                last_clock_sec = clock_str
            try:
                if proc.poll() is not None:
                    raise BrokenPipeError(f"FFmpeg exited with code {proc.returncode}")
                proc.stdin.write(last_image.tobytes())
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                restart_count += 1
                print(f"[SMS Overlay] FFmpeg dropped ({exc}); restarting #{restart_count} in 5s...", flush=True)
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=10)
                except Exception:
                    pass
                time.sleep(5)
                if time.monotonic() - start < duration:
                    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
                    print("[SMS Overlay] FFmpeg restarted.", flush=True)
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
    parser.add_argument("--url", default="", help="Comma-separated country inbox URLs (up to 4)")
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
