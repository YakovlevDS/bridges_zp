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


def _state(clause):
    """Стан у фрагменті: виграє остання згадка з урахуванням заперечень."""
    best = None
    for state, rx in (("closed", CLOSED), ("open", OPEN), ("partial", PARTIAL)):
        for m in rx.finditer(clause):
            prefix = clause[max(0, m.start() - 28):m.start()]
            if NEG_WINDOW.search(prefix):
                continue
            if best is None or m.start() > best[0]:
                best = (m.start(), state)
    return best[1] if best else None


def _objects(clause):
    keys = [k for k, rxs in OBJ_RX.items() if any(r.search(clause) for r in rxs)]
    if ALL_BRIDGES.search(clause):
        keys += [k for k in BRIDGE_KEYS if k not in keys]
    return keys


def classify(text):
    """Повертає {ключ: {"state", "sentence"}} — останній стан кожного обʼєкта в повідомленні."""
    result = {}
    for sent in SENT_SPLIT.split(text or ""):
        low = sent.lower().strip()
        if not low or IGNORE.search(low):
            continue
        m = DETOUR.search(low)
        if m:                       # відкидаємо все після «об'їзд…»
            low = low[:m.start()]
        for clause in CLAUSE_SPLIT.split(low):
            state = _state(clause)
            if not state:
                continue
            for k in _objects(clause):
                result[k] = {"state": state, "sentence": clean(sent)}
    return result


def _short(t):
    return t[:SNIPPET_LEN] + ("…" if len(t) > SNIPPET_LEN else "")


def _fmt(dt):
    return dt.astimezone(KYIV).strftime("%d.%m.%Y %H:%M")


def _ts_of(item):
    return (item or {}).get("ts") or ""


def determine_bridge(posts, key, prev, cache):
    signals = []
    for p in posts:  # вже відсортовані: найновіші першими
        res = cache.setdefault(id(p), classify(p.get("raw") or p["text"]))
        hit = res.get(key)
        if not hit:
            continue
        signals.append({
            "state": hit["state"],
            "text": _short(hit["sentence"]),
            "time": _fmt(p["time"]),
            "ts": p["time"].astimezone(timezone.utc).isoformat(),
            "source": p["source"],
            "url": p["url"],
        })
        if len(signals) == SHOW_POSTS:
            break

    # ── останній відомий статус зберігається між запусками ──
    last = prev.get("last_known")
    if not last and prev.get("posts"):          # міграція зі старого формату
        old = prev["posts"][0]
        if old.get("state") in ("open", "closed", "partial"):
            last = {
                "state": old["state"],
                "text": old.get("text", ""),
                "time": old.get("time", ""),
                "ts": old.get("ts"),
                "source": old.get("source", ""),
                "url": old.get("url", ""),
            }
    if signals and (not last or not last.get("ts") or signals[0]["ts"] >= last["ts"]):
        last = signals[0]
        note = f"За останнім повідомленням ({last['time']})"
    elif last:
        note = "Нових повідомлень немає — показано останній відомий статус"
    else:
        note = "Повідомлень про перекриття не знайдено — вважаємо відкритим"

    # два найновіші повідомлення: нові + раніше збережені, без дублів
    pool, seen = [], set()
    for p in signals + prev.get("posts", []):
        k = (p.get("url"), (p.get("text") or "")[:50])
        if k not in seen:
            seen.add(k)
            pool.append(p)
    pool.sort(key=_ts_of, reverse=True)

    status = (
        last["state"]
        if last and last.get("state") in ("open", "closed", "partial")
        else "open"
    )
    return {
        "name": NAMES[key],
        "status": status,
        "note": note,
        "last_known": last,
        "posts": pool[:SHOW_POSTS],
    }


def _status_url():
    repo = os.getenv("GITHUB_REPOSITORY", "YakovlevDS/bridges_zp")
    owner, name = repo.split("/", 1)
    return os.getenv("PREV_STATUS_URL",
                     f"https://{owner.lower()}.github.io/{name}/status.json")


def load_prev_payload():
    """Завантажує попередній повний status.json (з сайту або локально)."""
    for i in range(3):
        try:
            r = requests.get(
                _status_url(),
                params={"t": int(time.time())},
                headers=HEADERS,
                timeout=20,
            )
            if r.status_code == 404:
                break
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and isinstance(data.get("bridges"), dict):
                return data
        except Exception as e:
            print(f"[PREV] спроба {i + 1}: {e}")
            time.sleep(3 * (i + 1))
    try:
        with open("status.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("bridges"), dict):
                return data
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return {}


def main():
    prev_payload = load_prev_payload()
    prev = prev_payload.get("bridges", {})
    posts, ok, total = fetch_all()
    now = datetime.now(KYIV)

    if ok == 0 and prev:
        result = {
            "updated_at": prev_payload.get("updated_at") or now.strftime("%d.%m.%Y %H:%M"),
            "updated_ts": prev_payload.get("updated_ts") or now.astimezone(timezone.utc).isoformat(),
            "checked_at": now.strftime("%d.%m.%Y %H:%M"),
            "checked_ts": now.astimezone(timezone.utc).isoformat(),
            "sources_ok": 0,
            "sources_total": total,
            "warning": "Усі джерела повернули помилку (403) — збережено попередні статуси",
            "bridges": prev,
        }
        with open("status.json", "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("[WARN] ok == 0, попередні статуси збережено")
        return

    cache = {}
    result = {
        "updated_at": now.strftime("%d.%m.%Y %H:%M"),
        "updated_ts": now.astimezone(timezone.utc).isoformat(),
        "sources_ok": ok,
        "sources_total": total,
        "bridges": {
            k: determine_bridge(posts, k, prev.get(k, {}), cache)
            for k, _, _ in OBJECTS
        },
    }
    with open("status.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
