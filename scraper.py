import json
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

# ── 20 Telegram-каналів (веб-прев'ю t.me/s/<канал>) ─────────────────────────
TG_CHANNELS = [
    "zaborzp", "zp_news", "patrolpolice_zp", "anatomiya_zp", "its_zp",
    "truexazp", "zp_now", "zaporizhzhia_info", "ivan_fedorov_zp", "zoda_gov_ua",
    "zp_city_council", "suspilnezaporizhzhia", "inform_zp", "ria_m_zp",
    "subbota_zp", "actual_zp", "zp_live",
    # ПЕРЕВІРТЕ: нові кандидати, підставте реальні назви каналів
    "zp_dtp", "zaporizhzhia_alerts", "zp_traffic",
]

# ── 10 сайтів / RSS ─────────────────────────────────────────────────────────
WEB_FEEDS = [
    "https://zabor.zp.ua/www/rss.xml",
    "https://061.ua/rss",
    "https://inform.zp.ua/feed/",
    "https://forpost.media/feed/",
    "https://zp.vgorode.ua/rss",
    "https://subbota.ua/feed/",
    "https://actual.today/feed/",
    # ПЕРЕВІРТЕ: нові кандидати, підставте робочі RSS
    "https://suspilne.media/zaporizhzhia/rss/",
    "https://zp.depo.ua/rss",
    "https://tsn.ua/rss/full.rss",
]

SHOW_POSTS = 2      # скільки повідомлень показуємо на міст
SNIPPET_LEN = 220
KYIV = ZoneInfo("Europe/Kyiv")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

# (ключ, назва, ключові слова)
OBJECTS = [
    ("dniproges", "ДніпроГЕС (Гребля)",
     [r"дніпрогес", r"днепрогэс", r"гребл", r"плотин"]),
    ("arched_bridge", "Арковий міст", [r"арков", r"арочн"]),
    ("cable_bridge", "Новий вантовий міст",
     [r"вантов", r"нов(?:ий|им|ого|ому|ім) міст", r"нов(?:ый|ым|ого|ому) мост",
      r"нов(?:і|их|им|ими) мост", r"нов(?:ые|ых|ым|ыми) мост"]),
    ("preobrazhensky", "Мости Преображенського",
     [r"преображенськ", r"преображенск"]),
    ("beam_bridge", "Балочний міст (Старий Дніпро)",
     [r"балочн", r"балков", r"старий дніпро", r"старого дніпра",
      r"старый днепр", r"бабурк"]),
]
NAMES = {k: n for k, n, _ in OBJECTS}
BRIDGE_KEYS = [k for k, _, _ in OBJECTS if k != "dniproges"]
OBJ_RX = {k: [re.compile(p) for p in kws] for k, _, kws in OBJECTS}

ALL_BRIDGES = re.compile(r"(?:усі|всі|усіма|всіма|усіх|всіх)\s+мост|обидва\s+мост|обидвома\s+мост")
APOS = "[’'ʼ`]?"
# «об'їзд через Арковий міст» — це не статус Аркового мосту
DETOUR = re.compile(rf"об{APOS}(?:їзд|їзн|їха|їжд)|объезд|объехат|альтернатив|рекоменду|скористайтес")
# майбутнє / припущення / вантажівки — не поточний статус
IGNORE = re.compile(r"\bбуде\b|\bбудуть\b|можуть|може бути|можлив|плану|повідомим|вантажн|ймовірн")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
CLAUSE_SPLIT = re.compile(r",\s*(?:а|але|проте|тоді як)\s+|;\s*|\s[—–-]\s|\sале\s")
NEG_WINDOW = re.compile(r"(?:^|[\s,;(])не(?:\s+(?:було|буде|є|вже|зовсім|повністю))?\s*$")
RETRY_CODES = {408, 429, 500, 502, 503, 504}

CLOSED = re.compile(r"перекрит|перекрив|перекрил|перекрыт|закрит|закрил|закрыт|"
                    r"рух зупинен|заблокован|рух неможливий")
OPEN = re.compile(r"відкрит|відкрил|відновлен(?:о|и|а|і)\b|відновил|пустил|запустил|"
                  r"вільно|вільний|проїзд є|рух є|без обмежень|открыт|возобновлен|свободн")
PARTIAL = re.compile(r"(?<!без )обмежен|ускладнен|затор|пробк|стоїть|стоит|"
                     r"одну смугу|в один бік|частков|ограничен")


PROXY = os.getenv("PROXY_URL")      # https://bridges-proxy.1d3ddd.workers.dev/
PROXY_KEY = os.getenv("PROXY_KEY")  # той самий KEY, що у змінних воркера


def http_get(url):
    """Через Cloudflare-воркер, якщо задано PROXY_URL, інакше напряму."""
    last_resp = None
    for attempt in range(2):
        if PROXY:
            r = requests.get(
                PROXY,
                params={"key": PROXY_KEY, "url": url},
                headers=HEADERS,
                timeout=25,
            )
        else:
            r = requests.get(url, headers=HEADERS, timeout=12)
        last_resp = r
        if r.status_code not in RETRY_CODES:
            return r
        time.sleep(1.5 * (attempt + 1))
    return last_resp


def clean(t):
    return re.sub(r"\s+", " ", t or "").strip()


TG_PAGES = 6  # сторінок по ~20 постів: заглядаємо в історію каналу на кілька днів


def _tg_page(name, before=None):
    url = f"https://t.me/s/{name}" + (f"?before={before}" if before else "")
    r = http_get(url)
    if r.status_code != 200:
        print(f"[TG {r.status_code}] {name}")
        return None, None
    soup = BeautifulSoup(r.text, "html.parser")
    posts, ids = [], []
    for msg in soup.find_all("div", class_="tgme_widget_message_wrap"):
        owner = msg.find("div", class_="tgme_widget_message")
        post_id = owner.get("data-post") if owner else None
        if post_id and post_id.split("/")[-1].isdigit():
            ids.append(int(post_id.split("/")[-1]))
        text_div = (msg.select_one("div.tgme_widget_message_text.js-message_text")
                    or next((d for d in msg.find_all("div", class_="tgme_widget_message_text")
                             if "js-message_reply_text" not in d.get("class", [])), None))
        time_tag = msg.find("time", class_="time")
        if not text_div or not time_tag or not time_tag.get("datetime"):
            continue
        dt = datetime.fromisoformat(time_tag["datetime"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        raw = text_div.get_text(separator="\n")
        posts.append({
            "text": clean(raw), "raw": raw, "time": dt, "source": "@" + name,
            "url": f"https://t.me/{post_id}" if post_id else url,
        })
    return posts, (min(ids) if ids else None)


def parse_tg(name):
    posts, before = [], None
    try:
        for _ in range(TG_PAGES):
            prev_before = before
            page, before = _tg_page(name, before)
            if page is None:
                return posts or None
            posts.extend(page)
            if not before or before == prev_before:
                break
    except Exception as e:
        print(f"[TG ERR] {name}: {e}")
        return posts or None
    return posts


def parse_web(url):
    posts = []
    host = urlparse(url).netloc
    try:
        r = http_get(url)
        if r.status_code != 200:
            print(f"[WEB {r.status_code}] {host}")
            return None
        text = r.text or ""
        if "<html" in text[:300].lower() and "<rss" not in text.lower() and "<feed" not in text.lower():
            print(f"[WEB HTML] {host}")
            return None
        # воркер віддає текст у UTF-8, тому прибираємо XML-декларацію з іншим encoding
        xml_text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
        root = ET.fromstring(xml_text.encode("utf-8"))
        for item in root.findall(".//item")[:20]:
            pub = (item.findtext("pubDate") or "").strip()
            if not pub:
                continue
            try:
                dt = parsedate_to_datetime(pub)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            title = clean(item.findtext("title"))
            desc = clean(BeautifulSoup(item.findtext("description") or "",
                                       "html.parser").get_text(" "))
            posts.append({
                "text": f"{title}. {desc}" if desc else title,
                "raw": f"{title}. {desc}" if desc else title,
                "time": dt,
                "source": host,
                "url": clean(item.findtext("link")) or url,
            })
    
