"""Статус проїзду мостами Запоріжжя: Telegram (t.me/s/<канал>) + сайти -> data/bridges.json.
Історія подій береться з попереднього деплою на GitHub Pages (як у schedule-lights-cities)."""
import json, os, re, sys, urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

OBJECTS = [  # id, назва, regexp у тексті
    ("dam", "Гребля ДніпроГЕС", r"гребл|дніпрогес"),
    ("cable", "Вантовий міст", r"вантов"),
    ("preobr", "Міст Преображенського", r"преображенськ"),
    ("arch", "Арковий міст", r"арков|арочн"),
    ("balka", "Балковий міст", r"балков"),
]
TELEGRAM = ["zoda_gov_ua"]               # імена публічних каналів без @ — додавайте свої
WEB = ["https://zp.gov.ua/news"]         # сторінки новин
OUT = "data/bridges.json"
KEEP_DAYS = 3
TZ = ZoneInfo("Europe/Kyiv")
NTFY = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
TOPIC = os.environ.get("NTFY_TOPIC", "yakovlevds-mosty-zp")
REPO = os.environ.get("GITHUB_REPOSITORY", "YakovlevDS/zp-bridges")
PAGES = os.environ.get("PAGES_URL", "https://%s.github.io/%s/" % tuple(REPO.split("/")))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
           "Accept-Language": "uk-UA,uk;q=0.9"}


dfrom urllib.parse import quote
PROXY_URL = os.environ.get("PROXY_URL", "")
PROXY_KEY = os.environ.get("PROXY_KEY", "")


def get(url):
    if PROXY_URL:
        try:
            r = requests.get(f"{PROXY_URL}?key={PROXY_KEY}&url={quote(url, safe='')}", timeout=30)
            r.raise_for_status()
            if len(r.text) > 500:
                return r.text
        except Exception as e:
            print("::warning::proxy", url, e)
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


def iso(ts):
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_telegram(ch):
    soup = BeautifulSoup(get(f"https://t.me/s/{ch}"), "html.parser")
    out = []
    for w in soup.select(".tgme_widget_message_wrap"):
        for br in w.find_all("br"):
            br.replace_with("\n")
        t = w.select_one(".tgme_widget_message_text")
        a = w.select_one("a.tgme_widget_message_date")
        tm = a.find("time") if a else None
        if t and tm and tm.get("datetime"):
            out.append({"text": t.get_text().strip(), "ts": iso(tm["datetime"]), "url": a.get("href"), "src": "@" + ch})
    return out


def from_web(page):
    from urllib.parse import urljoin, urlparse
    soup = BeautifulSoup(get(page), "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        if re.search(r"міст|гребл", a.get_text(), re.I):
            u = urljoin(page, a["href"])
            if u not in links:
                links.append(u)
    out = []
    for u in links[:8]:
        try:
            s = BeautifulSoup(get(u), "html.parser")
            m = s.find("meta", property="article:published_time")
            ts = (m and m.get("content")) or (s.find("time", datetime=True) or {}).get("datetime")
            h1 = s.find("h1")
            title = h1.get_text().strip() if h1 else ""
            body = (s.find("article") or s).get_text(" ", strip=True)[:500]
            if ts and title:
                out.append({"text": f"{title}. {body}", "ts": iso(ts), "url": u, "src": urlparse(page).hostname})
        except Exception as e:
            print("skip", u, e)
    return out


RX_SKIP = re.compile(r"об.?їзд|об.?їха|вантаж|маршрут", re.I)
RX_STATES = [  # (стан, regexp) - береться той, що зустрічається в реченні ОСТАННІМ
    ("partial", re.compile(r"частков\w*|обмежен\w*|односмуг\w*", re.I)),
    ("open", re.compile(r"відновлен[оі]|відновил\w*|відкрит[оі]\b|відкрили|запущен\w*|дозволен\w*|рух\s+є", re.I)),
    ("closed", re.compile(r"перекрит[оі]\b|перекрил\w*|закрит[оі]\b|закрил\w*|заборонен\w*|призупинен\w*|не\s+рухається", re.I)),
]


def state_of(s):
    best, pos = None, -1
    for st, rx in RX_STATES:
        for m in rx.finditer(s):
            if m.end() > pos:
                best, pos = st, m.end()
    return best


def objects_in(s):
    return [oid for oid, _, rx in OBJECTS if re.search(rx, s, re.I)]


def classify(msg):
    """Кожне речення -> (об'єкт, стан). Якщо в реченні немає назви мосту - беремо з усього повідомлення."""
    text = msg["text"]
    all_objs = objects_in(text)
    ev = []
    for s in (x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text)):
        if not s or RX_SKIP.search(s):
            continue
        st = state_of(s)
        if not st:
            continue
        for oid in objects_in(s) or all_objs:
            ev.append({"obj": oid, "state": st, "ts": msg["ts"], "text": s[:200], "url": msg["url"], "src": msg["src"]})
    return ev


def load_prev():
    try:
        return json.load(open(OUT, encoding="utf-8"))
    except Exception:
        pass
    try:
        with urllib.request.urlopen(PAGES + OUT, timeout=20) as r:
            return json.load(r)
    except Exception as e:
        print("немає попереднього файлу:", e)
        return {}


def notify(prev, objects):
    old = {o["id"]: o["state"] for o in prev.get("objects", [])}
    label = {"open": "відкрито", "closed": "закрито", "partial": "обмежено"}
    for o in objects:
        if o["state"] in label and old.get(o["id"]) not in (None, "unknown", o["state"]):
            try:
                req = urllib.request.Request(f"{NTFY}/{TOPIC}", data=f"{o['name']}: {label[o['state']]}".encode(), method="POST",
                                             headers={"Title": "Мости Запоріжжя".encode("utf-8"), "Tags": "bridge_at_night"})
                urllib.request.urlopen(req, timeout=20).read()
            except Exception as e:
                print("::warning::ntfy", e)


def main():
    prev = load_prev()
    msgs = []
    for ch in TELEGRAM:
        try:
            got = from_telegram(ch); msgs += got
            print(f"tg @{ch}: повідомлень {len(got)}, найновіше {max((m['ts'] for m in got), default='-')}")
        except Exception as e:
            print(f"::warning::tg {ch}: {e}")
    for p in WEB:
        try:
            got = from_web(p); msgs += got
            print(f"web {p}: статей {len(got)}, найновіша {max((m['ts'] for m in got), default='-')}")
        except Exception as e:
            print(f"::warning::web {p}: {e}")
    if not msgs:
        print("::error::жодне джерело не повернуло повідомлень - статус не оновлено")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pool = {}
    for e in prev.get("events", []) + [e for m in msgs for e in classify(m)]:
        if e["ts"] >= cutoff:
            pool[(e["obj"], e["ts"], e["state"])] = e
    events = sorted(pool.values(), key=lambda e: e["ts"], reverse=True)[:200]
    objects = []
    for oid, name, _ in OBJECTS:
        last = next((e for e in events if e["obj"] == oid), None)
        objects.append({"id": oid, "name": name, "state": last["state"] if last else "unknown",
                        "since": last["ts"] if last else None, "url": last["url"] if last else None,
                        "src": last["src"] if last else None})
    notify(prev, objects)
    os.makedirs("data", exist_ok=True)
    json.dump({"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "objects": objects, "events": events},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("події:", len(events))


if __name__ == "__main__":
    main()
