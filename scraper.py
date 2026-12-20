import json
import os
import random
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse, parse_qs
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

TG_CHANNELS = [
    "zaborzp", "zp_news", "patrolpolice_zp", "anatomiya_zp", "its_zp",
    "truexazp", "zp_now", "zaporizhzhia_info", "ivan_fedorov_zp", "zoda_gov_ua",
    "zp_city_council", "suspilnezaporizhzhia", "inform_zp", "ria_m_zp",
    "subbota_zp", "actual_zp", "zp_live", "zp_dtp", "zaporizhzhia_alerts",
    "zp_traffic", "regina_harchenko", "dsns_zp", "zaporizhzhiatransport",
    "zp_oblenergo", "vodokanal_zp", "forpost_zp", "mig_gazeta",
    "spravzhne_media", "accent_zp", "zp_vgorode", "etozp",
    "zaporizhzhia_times", "safe_zp", "radar_zp", "monitor_zp",
]

WEB_FEEDS = [
    "https://zabor.zp.ua/feed/",
    "https://061.ua/rss",
    "https://inform.zp.ua/feed/",
    "https://forpost.media/feed/",
    "https://vgorode.ua/rss/",
    "https://subbota.ua/feed/",
    "https://actual.today/feed/",
    "https://suspilne.media/rss/zaporizhzhia.rss",
    "https://suspilne.media/rss/all.rss",
    "https://depo.ua/rss/zp",
    "https://tsn.ua/rss/full.rss",
    "https://mig.com.ua/feed/",
    "https://akzent.zp.ua/feed/",
    "https://spravzhne.media/feed/",
    "https://ria-m.tv/feed/",
    "https://www.ukrinform.ua/rss/block-lastnews",
    "https://news.google.com/rss/search?q=%D0%B3%D1%80%D0%B5%D0%B1%D0%BB%D1%8F+%D0%B7%D0%B0%D0%BF%D0%BE%D1%80%D1%96%D0%B6%D0%B6%D1%8F+%D0%BC%D1%96%D1%81%D1%82&hl=uk&gl=UA&ceid=UA:uk",
    "https://news.google.com/rss/search?q=%D0%B0%D1%80%D0%BA%D0%BE%D0%B2%D0%B8%D0%B9+%D0%BC%D1%96%D1%81%D1%82+%D0%97%D0%B0%D0%BF%D0%BE%D1%80%D1%96%D0%B6%D0%B6%D1%8F&hl=uk&gl=UA&ceid=UA:uk",
    "https://news.google.com/rss/search?q=%D0%B2%D0%B0%D0%BD%D1%82%D0%BE%D0%B2%D0%B8%D0%B9+%D0%BC%D1%96%D1%81%D1%82+%D0%97%D0%B0%D0%BF%D0%BE%D1%80%D1%96%D0%B6%D0%B6%D1%8F&hl=uk&gl=UA&ceid=UA:uk",
]

SHOW_POSTS = 2
SNIPPET_LEN = 220
KYIV = ZoneInfo("Europe/Kyiv")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
}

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
DETOUR = re.compile(rf"об{APOS}(?:їзд|їзн|їха|їжд)|объезд|объехат|альтернатив|рекоменду|скористайтес")
IGNORE = re.compile(r"\bбуде\b|\bбудуть\b|можуть|може бути|можлив|плану|повідомим|вантажн|ймовірн")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
CLAUSE_SPLIT = re.compile(r",\s*(?:а|але|проте|тоді як)\s+|;\s*|\s[—–-]\s|\sале\s")
NEG_WINDOW = re.compile(r"(?:^|[\s,;(])не(?:\s+(?:було|буде|є|вже|зовсім|повністю))?\s*$")
ERRORS = dict()
STALE_HOURS = float(os.getenv("STALE_HOURS", "3"))
RETRY_CODES = {408, 429, 500, 502, 503, 504}

CLOSED = re.compile(r"перекрит|перекрив|перекрил|перекрыт|закрит|закрил|закрыт|"
                    r"рух зупинен|заблокован|рух неможливий")
OPEN = re.compile(r"відкрит|відкрил|відновлен(?:о|и|а|і)\b|відновил|пустил|запустил|"
                  r"вільно|вільний|проїзд є|рух є|без обмежень|открыт|возобновлен|свободн")
PARTIAL = re.compile(r"(?<!без )обмежен|ускладнен|затор|пробк|стоїть|стоит|"
                     r"одну смугу|в один бік|частков|ограничен")

PROXY = os.getenv("PROXY_URL")
PROXY_KEY = os.getenv("PROXY_KEY")
_thread_local = threading.local()


def _get_session():
    if not hasattr(_thread_local, "session"):
        s = requests.Session()
        s.headers.update(HEADERS)
        _thread_local.session = s
    return _thread_local.session


def http_get(url):
    session = _get_session()
    last_resp = None
    for attempt in range(2):
        if PROXY:
            r = session.get(PROXY, params={"key": PROXY_KEY, "url": url}, timeout=20)
        else:
            r = session.get(url, timeout=12)
        last_resp = r
        if r.status_code not in RETRY_CODES:
            return r
        time.sleep(1.0 * (attempt + 1) + random.uniform(0.1, 0.4))
    return last_resp


def clean(t):
    return re.sub(r"\s+", " ", t or "").strip()
TG_PAGES = 3


def _tg_page(name, before=None):
    url = f"https://t.me/s/{name}" + (f"?before={before}" if before else "")
    r = http_get(url)
    if r.status_code != 200:
        print(f"[TG {r.status_code}] {name}")
        ERRORS[name] = f"HTTP {r.status_code}"
        return None, None
    soup = BeautifulSoup(r.text, "html.parser")
    posts = list()
    ids = list()
    for msg in soup.find_all("div", class_="tgme_widget_message_wrap"):
        owner = msg.find("div", class_="tgme_widget_message")
        post_id = owner.get("data-post") if owner else None
        if post_id and post_id.split("/")[-1].isdigit():
            ids.append(int(post_id.split("/")[-1]))
        text_div = (msg.select_one("div.tgme_widget_message_text.js-message_text")
                    or next((d for d in msg.find_all("div", class_="tgme_widget_message_text")
                             if "js-message_reply_text" not in d.get("class", list())), None))
        time_tag = msg.find("time", class_="time")
        if not text_div or not time_tag or not time_tag.get("datetime"):
            continue
        dt = datetime.fromisoformat(time_tag["datetime"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        raw = text_div.get_text(separator="\n")
        posts.append({
            "text": clean(raw),
            "raw": raw,
            "time": dt,
            "source": "@" + name,
            "url": f"https://t.me/{post_id}" if post_id else url,
        })
    return posts, (min(ids) if ids else None)


def parse_tg(name):
    posts = list()
    before = None
    try:
        for page_idx in range(TG_PAGES):
            if page_idx > 0:
                time.sleep(random.uniform(0.15, 0.35))
            prev_before = before
            page, before = _tg_page(name, before)
            if page is None:
                return posts or None
            posts.extend(page)
            if not before or before == prev_before:
                break
    except Exception as e:
        print(f"[TG ERR] {name}: {e}")
        ERRORS[name] = str(e)[:80]
        return posts or None
    return posts


def _parse_date(date_str):
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
    except Exception:
        try:
            dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def parse_web(url):
    posts = list()
    host = urlparse(url).netloc
    try:
        r = http_get(url)
        if r.status_code != 200:
            print(f"[WEB {r.status_code}] {host}")
            ERRORS[url] = f"HTTP {r.status_code}"
            return None
        text = r.text or ""
        head = text[:2000].lower()
        if "<html" in head and "<rss" not in head and "<feed" not in head:
            print(f"[WEB HTML] {host}")
            ERRORS[url] = "не RSS (HTML)"
            return None
        xml_text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
        root = ET.fromstring(xml_text.encode("utf-8"))

        items = root.findall(".//item")[:20]
        if items:
            for item in items:
                dt = _parse_date((item.findtext("pubDate") or "").strip())
                if not dt:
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
        else:
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            entries = root.findall(".//atom:entry", ns)[:20] or root.findall(".//entry")[:20]
            for entry in entries:
                pub = (entry.findtext("atom:updated", default="", namespaces=ns)
                       or entry.findtext("atom:published", default="", namespaces=ns)
                       or entry.findtext("updated") or entry.findtext("published") or "").strip()
                dt = _parse_date(pub)
                if not dt:
                    continue
                title = clean(entry.findtext("atom:title", default="", namespaces=ns) or entry.findtext("title"))
                summary = (entry.findtext("atom:summary", default="", namespaces=ns)
                           or entry.findtext("summary") or "")
                desc = clean(BeautifulSoup(summary, "html.parser").get_text(" "))
                link_el = entry.find("atom:link", ns) if entry.find("atom:link", ns) is not None else entry.find("link")
                link = link_el.get("href") if link_el is not None else url
                posts.append({
                    "text": f"{title}. {desc}" if desc else title,
                    "raw": f"{title}. {desc}" if desc else title,
                    "time": dt,
                    "source": host,
                    "url": clean(link) or url,
                })
    except Exception as e:
        print(f"[WEB ERR] {host}: {e}")
        ERRORS[url] = str(e)[:80]
        return None
    return posts
def _label(kind, a):
    if kind == "tg":
        return "@" + a
    u = urlparse(a)
    q = parse_qs(u.query).get("q")
    return u.netloc + (f" (пошук: {q[0]})" if q else u.path)


def _run_job(job):
    fn, a = job
    kind = "tg" if fn is parse_tg else "web"
    try:
        res = fn(a)
    except Exception as e:
        res = None
        ERRORS[a] = str(e)[:80]
    newest = max((p["time"] for p in res), default=None) if res else None
    st = {
        "name": _label(kind, a),
        "kind": kind,
        "ok": res is not None,
        "posts": len(res or []),
        "newest_ts": newest.astimezone(timezone.utc).isoformat() if newest else None,
        "newest": _fmt(newest) if newest else None,
        "error": ERRORS.get(a),
    }
    return res, st


def fetch_all():
    tg_unique = list(dict.fromkeys(TG_CHANNELS))
    web_unique = list(dict.fromkeys(WEB_FEEDS))
    jobs = [(parse_tg, n) for n in tg_unique] + [(parse_web, u) for u in web_unique]
    all_posts = list()
    stats = list()
    ok = 0
    with ThreadPoolExecutor(max_workers=10) as ex:
        for res, st in [f.result() for f in [ex.submit(_run_job, j) for j in jobs]]:
            stats.append(st)
            if res is not None:
                ok += 1
                all_posts.extend(res)
    all_posts.sort(key=lambda p: p["time"], reverse=True)
    seen = set()
    unique = list()
    for p in all_posts:
        key = re.sub(r"\W+", "", p["text"].lower())[:80]
        if key not in seen:
            seen.add(key)
            unique.append(p)
    stats.sort(key=lambda x: (x["newest_ts"] or "", x["ok"]), reverse=True)
    print(f"Sources OK: {ok}/{len(jobs)}, posts: {len(unique)}")
    return unique, ok, len(jobs), stats


def _state(clause):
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
    result = dict()
    for sent in SENT_SPLIT.split(text or ""):
        low = sent.lower().strip()
        if not low or IGNORE.search(low):
            continue
        m = DETOUR.search(low)
        if m:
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


def _time_of(item):
    """Точний час повідомлення (Київ): беремо готовий рядок або рахуємо з ts."""
    if not item:
        return ""
    ts = item.get("ts")
    if ts:
        try:
            return _fmt(datetime.fromisoformat(ts))
        except ValueError:
            pass
    return item.get("time") or ""


def _mention(posts, key):
    """Найновіша згадка об'єкта в джерелах (навіть без зрозумілого статусу)."""
    for p in posts:
        raw = p.get("raw") or p["text"]
        low = raw.lower()
        if any(r.search(low) for r in OBJ_RX[key]) or (
                key in BRIDGE_KEYS and ALL_BRIDGES.search(low)):
            return {
                "time": _fmt(p["time"]),
                "ts": p["time"].astimezone(timezone.utc).isoformat(),
                "source": p["source"],
                "url": p["url"],
            }
    return None


def determine_bridge(posts, key, prev, cache, checked=None):
    signals = list()
    for p in posts:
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

    last = prev.get("last_known")
    if not last and prev.get("posts"):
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
    if last:
        last = dict(last, time=_time_of(last))

    mention = _mention(posts, key)
    if last:
        note = f"Останнє повідомлення: {last['time']}"
    else:
        checked_txt = f" (перевірено {_fmt(checked)})" if checked else ""
        note = f"Повідомлень про перекриття в джерелах не знайдено — вважаємо відкритим{checked_txt}"
        if mention:
            note += f". Остання згадка: {mention['time']}"

    pool = list()
    seen = set()
    for p in signals + prev.get("posts", list()):
        if not p.get("ts"):
            continue
        k = (p.get("url"), (p.get("text") or "")[:50])
        if k not in seen:
            seen.add(k)
            pool.append(dict(p, time=_time_of(p)))
    pool.sort(key=_ts_of, reverse=True)

    status = (
        last["state"]
        if last and last.get("state") in ("open", "closed", "partial")
        else "open"
    )
    if last and status in ("closed", "partial") and last.get("ts"):
        now_utc = (checked or datetime.now(timezone.utc)).astimezone(timezone.utc)
        age_h = (now_utc - datetime.fromisoformat(last["ts"])).total_seconds() / 3600
        if age_h > STALE_HOURS:
            status = "unknown"
            note = (f"Свіжих повідомлень немає (понад {STALE_HOURS} год). "
                    f"Останнє: {last['time']} — актуальність не підтверджена")
    return {
        "name": NAMES[key],
        "status": status,
        "note": note,
        "last_known": last,
        "mention": mention,
        "posts": pool[:SHOW_POSTS],
    }


def _status_url():
    repo = os.getenv("GITHUB_REPOSITORY", "YakovlevDS/bridges_zp")
    owner, name = repo.split("/", 1)
    return os.getenv("PREV_STATUS_URL",
                     f"https://{owner.lower()}.github.io/{name}/status.json")


def load_prev_payload():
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
    return dict()


def main():
    prev_payload = load_prev_payload()
    prev = prev_payload.get("bridges", dict())
    posts, ok, total, stats = fetch_all()
    now = datetime.now(KYIV)

    if ok == 0 and prev:
        result = {
            "updated_at": prev_payload.get("updated_at") or now.strftime("%d.%m.%Y %H:%M"),
            "updated_ts": prev_payload.get("updated_ts") or now.astimezone(timezone.utc).isoformat(),
            "checked_at": now.strftime("%d.%m.%Y %H:%M"),
            "checked_ts": now.astimezone(timezone.utc).isoformat(),
            "sources_ok": 0,
            "sources_total": total,
            "sources": stats,
            "warning": "Усі джерела повернули помилку — збережено попередні статуси",
            "bridges": prev,
        }
        with open("status.json", "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("[WARN] ok == 0, попередні статуси збережено")
        return

    cache = dict()
    no_data = ok == 0
    result = {
        "updated_at": now.strftime("%d.%m.%Y %H:%M"),
        "updated_ts": now.astimezone(timezone.utc).isoformat(),
        "checked_at": now.strftime("%d.%m.%Y %H:%M"),
        "checked_ts": now.astimezone(timezone.utc).isoformat(),
        "latest_post_at": _fmt(posts[0]["time"]) if posts else None,
        "latest_post_ts": posts[0]["time"].astimezone(timezone.utc).isoformat() if posts else None,
        "sources_ok": ok,
        "sources_total": total,
        "sources": stats,
        "bridges": {
            k: determine_bridge(posts, k, prev.get(k, dict()), cache, now)
            for k, _, _ in OBJECTS
        },
    }
    if no_data:
        result["warning"] = "Жодне джерело не відповіло — статуси невідомі"
        for b in result["bridges"].values():
            b["status"] = "unknown"
            b["note"] = f"Джерела недоступні (перевірено {_fmt(now)})"
    with open("status.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"status.json written: sources {ok}/{total}")


if __name__ == "__main__":
    main()
