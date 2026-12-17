import json
import os
import re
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

BRIDGES_CONFIG = {
    "dniproges": {"name": "ДніпроГЕС (Гребля)",
                  "keywords": [r"дніпрогес", r"днепрогэс", r"гребл", r"плотин"]},
    "arched_bridge": {"name": "Арковий міст",
                      "keywords": [r"арков", r"арочн"]},
    "cable_bridge": {"name": "Новий вантовий міст",
                     "keywords": [r"вантов", r"новий міст", r"новый мост",
                                  r"нові мости", r"новые мосты"]},
    "preobrazhensky": {"name": "Мости Преображенського",
                       "keywords": [r"преображенськ", r"преображенск"]},
    "beam_bridge": {"name": "Балочний міст (Старий Дніпро)",
                    "keywords": [r"балочн", r"балков", r"старий дніпро",
                                 r"старый днепр", r"бабурк"]},
}

CLOSED_PATTERNS = [
    r"перекрит", r"перекрыт", r"закрит", r"закрыт",
    r"рух обмежено", r"движение ограничено", r"обмеження руху",
    r"стоїть", r"стоит", r"пробк", r"затор", r"ускладнен",
]
OPEN_PATTERNS = [
    r"відкрит", r"открыт", r"рух відновлено", r"движение возобновлено",
    r"вільн", r"свободн", r"проїзд є", r"проезд есть", r"рух відкрито",
]


PROXY = os.getenv("PROXY_URL")      # https://bridges-proxy.1d3ddd.workers.dev/
PROXY_KEY = os.getenv("PROXY_KEY")  # той самий KEY, що у змінних воркера


def http_get(url):
    """Через Cloudflare-воркер, якщо задано PROXY_URL, інакше напряму."""
    if PROXY:
        return requests.get(PROXY, params={"key": PROXY_KEY, "url": url},
                            headers=HEADERS, timeout=25)
    return requests.get(url, headers=HEADERS, timeout=12)


def clean(t):
    return re.sub(r"\s+", " ", t or "").strip()


def parse_tg(name):
    url = f"https://t.me/s/{name}"
    posts = []
    try:
        r = http_get(url)
        if r.status_code != 200:
            print(f"[TG {r.status_code}] {name}")
            return None
        soup = BeautifulSoup(r.text, "html.parser")
        for msg in soup.find_all("div", class_="tgme_widget_message_wrap")[-20:]:
            text_div = msg.find("div", class_="tgme_widget_message_text")
            time_tag = msg.find("time", class_="time")
            if not text_div or not time_tag or not time_tag.get("datetime"):
                continue
            dt = datetime.fromisoformat(time_tag["datetime"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            owner = msg.find("div", class_="tgme_widget_message")
            post_id = owner.get("data-post") if owner else None
            posts.append({
                "text": clean(text_div.get_text(separator=" ")),
                "time": dt,
                "source": "@" + name,
                "url": f"https://t.me/{post_id}" if post_id else url,
            })
    except Exception as e:
        print(f"[TG ERR] {name}: {e}")
        return None
    return posts


def parse_web(url):
    posts = []
    host = urlparse(url).netloc
    try:
        r = http_get(url)
        if r.status_code != 200:
            print(f"[WEB {r.status_code}] {host}")
            return None
        # воркер віддає текст у UTF-8, тому прибираємо XML-декларацію з іншим encoding
        xml_text = re.sub(r"^\s*<\?xml[^>]*\?>", "", r.text)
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
                "time": dt,
                "source": host,
                "url": clean(item.findtext("link")) or url,
            })
    except Exception as e:
        print(f"[WEB ERR] {host}: {e}")
        return None
    return posts


def fetch_all():
    jobs = [(parse_tg, n) for n in TG_CHANNELS] + [(parse_web, u) for u in WEB_FEEDS]
    all_posts, ok = [], 0
    with ThreadPoolExecutor(max_workers=15) as ex:
        for res in [f.result() for f in [ex.submit(fn, a) for fn, a in jobs]]:
            if res is not None:
                ok += 1
                all_posts.extend(res)
    # найновіші першими + прибираємо дублі (одна новина в кількох джерелах)
    all_posts.sort(key=lambda p: p["time"], reverse=True)
    seen, unique = set(), []
    for p in all_posts:
        key = re.sub(r"\W+", "", p["text"].lower())[:80]
        if key not in seen:
            seen.add(key)
            unique.append(p)
    print(f"Sources OK: {ok}/{len(jobs)}, posts: {len(unique)}")
    return unique, ok, len(jobs)


def classify(text):
    closed = any(re.search(p, text) for p in CLOSED_PATTERNS)
    opened = any(re.search(p, text) for p in OPEN_PATTERNS)
    if closed and not opened:
        return "closed"
    if opened and not closed:
        return "open"
    return None


def determine_bridge(posts, key, old_bridges):
    cfg = BRIDGES_CONFIG[key]
    signals = []
    for p in posts:  # вже відсортовані: найновіші першими
        sentences = re.split(r"(?<=[.!?])\s+", p["text"].lower())
        # аналізуємо лише речення, де згадано саме цей міст
        relevant = " ".join(s for s in sentences
                            if any(re.search(k, s) for k in cfg["keywords"]))
        if not relevant:
            continue
        state = classify(relevant)
        if not state:
            continue
        signals.append({
            "state": state,
            "text": p["text"][:SNIPPET_LEN] + ("…" if len(p["text"]) > SNIPPET_LEN else ""),
            "time": p["time"].astimezone(KYIV).strftime("%d.%m %H:%M"),
            "source": p["source"],
            "url": p["url"],
        })
        if len(signals) == SHOW_POSTS:
            break

    prev = old_bridges.get(key, {})
    if signals:
        status = signals[0]["state"]  # останнє повідомлення визначає статус
        note = f"За останнім повідомленням ({signals[0]['time']})"
        shown = signals
    else:
        status = prev.get("status", "unknown")
        note = "Свіжих повідомлень немає — збережено попередній статус"
        shown = prev.get("posts", [])
    return {"name": cfg["name"], "status": status, "note": note, "posts": shown}


def main():
    try:
        with open("status.json", "r", encoding="utf-8") as f:
            old_bridges = json.load(f).get("bridges", {})
    except (FileNotFoundError, json.JSONDecodeError):
        old_bridges = {}

    posts, ok, total = fetch_all()
    result = {
        "updated_at": datetime.now(KYIV).strftime("%d.%m.%Y %H:%M"),
        "sources_ok": ok,
        "sources_total": total,
        "bridges": {k: determine_bridge(posts, k, old_bridges) for k in BRIDGES_CONFIG},
    }
    with open("status.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
