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
TELEGRAM = ["zoda_gov_ua", "patrolpolicezp", "monitorsmy", "operatyvnohlep"]  # імена публічних каналів без @ — додавайте свої
WEB = ["https://zp.gov.ua/news"]         # сторінки новин
# запасне джерело без Telegram: заголовки новин із Google News RSS (працює, коли t.me не віддається з IP GitHub)
RSS = ["https://news.google.com/rss/search?q=" + q + "&hl=uk&gl=UA&ceid=UA:uk" for q in (
    "Запоріжжя+міст+перекрито+when:1d", "Запоріжжя+гребля+ДніпроГЕС+рух+when:1d", "Запоріжжя+мости+відновлено+рух+when:1d")]
OUT = "data/bridges.json"
KEEP_DAYS = 3
TZ = ZoneInfo("Europe/Kyiv")
NTFY = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
TOPIC = os.environ.get("NTFY_TOPIC", "yakovlevds-mosty-zp")
REPO = os.environ.get("GITHUB_REPOSITORY", "YakovlevDS/zp-bridges")
PAGES = os.environ.get("PAGES_URL", "https://%s.github.io/%s/" % tuple(REPO.split("/")))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
           "Accept-Language": "uk-UA,uk;q=0.9"}


from urllib.parse import quote
PROXY_URL = os.environ.get("PROXY_URL", "")
PROXY_KEY = os.environ.get("PROXY_KEY", "")
_proxy_dead = False   # після першого 401/403 від проксі (невірний ключ/домен не дозволено) далі ходимо напряму


def get(url):
    global _proxy_dead
    if PROXY_URL and not _proxy_dead:
        try:
            r = requests.get(f"{PROXY_URL}?key={PROXY_KEY}&url={quote(url, safe='')}", timeout=30)
            r.raise_for_status()
            if len(r.text) > 500:
                return r.text
        except Exception as e:
            print("::warning::proxy", url, e)
            if any(c in str(e) for c in ("401", "403")):
                _proxy_dead = True
                print("::warning::проксі відхиляє запити (401/403) - перевірте PROXY_KEY; далі напряму")
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


def iso(ts):
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tg_page(ch, before=None):
    url = f"https://t.me/s/{ch}" + (f"?before={before}" if before else "")
    soup = BeautifulSoup(get(url), "html.parser")
    out, ids = [], []
    for w in soup.select(".tgme_widget_message_wrap"):
        for br in w.find_all("br"):
            br.replace_with("\n")
        # js-message_text - саме текст допису; без цього select_one в reply-повідомленнях бере цитату
        t = w.select_one(".tgme_widget_message_text.js-message_text") or w.select_one(".tgme_widget_message_text")
        a = w.select_one("a.tgme_widget_message_date")
        tm = a.find("time") if a else None
        m = re.search(r"/(\d+)$", a.get("href", "")) if a else None
        if m:
            ids.append(int(m.group(1)))
        if t and tm and tm.get("datetime"):
            out.append({"text": t.get_text().strip(), "ts": iso(tm["datetime"]), "url": a.get("href"), "src": "@" + ch})
    return out, (min(ids) if ids else None)


def from_telegram(ch, pages=4):
    """t.me/s віддає ~20 останніх дописів; ОВА під час атак постить дуже часто, тому читаємо кілька сторінок назад.
    Помилка на 2-й і далі сторінках не відкидає вже отримане."""
    out, before = [], None
    for i in range(pages):
        try:
            got, before = _tg_page(ch, before)
        except Exception as e:
            if i == 0:
                raise
            print(f"::warning::tg @{ch}: сторінка {i + 1} не завантажилась ({e}), беремо що є")
            break
        out += got
        if not got or before is None:
            break
    return out


def from_web(page):
    from urllib.parse import urljoin, urlparse
    soup = BeautifulSoup(get(page), "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        if re.search(r"\bміст\b|\bмост\w*|гребл\w*|дніпрогес", a.get_text(), re.I):  # не "Місто" (місто = city)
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


RX_SKIP = re.compile(r"вантаж", re.I)                              # заборона транзиту вантажівок - не стан мосту
RX_FUTURE = re.compile(r"\bбуде\b|\bбудуть\b|можуть|можлив\w*|\bможе\b|[ув]\s+разі|якщо|планує\w*|перекриють|попереджа\w*", re.I)
RX_DETOUR = re.compile(r"об.?їзд\w*|об.?їха\w*|об.?їжд\w*|альтернатив\w*", re.I)  # від цього слова до кінця клаузи - маршрут, не стан
RX_CLAUSE = re.compile(r";|,?\s+(?:а|але|проте|однак)\s+", re.I)
RX_ALL = re.compile(r"(?:усіх|усі|усіма|всіх|всі|всіма)\s+(?:\w+\s+)?(?:мост\w*|переправ\w*)", re.I)
RX_STATES = [  # (стан, regexp) - береться той, що зустрічається в клаузі ОСТАННІМ
    ("partial", re.compile(r"частков\w*|обмежен\w*|обмежил\w*|односмуг\w*|реверсивн\w*", re.I)),
    ("open", re.compile(r"відновлен[оіа]\b|відновил\w*|відкрит\w*|відкрил\w*|запущен\w*|дозволен\w*|пустил\w*|пропуска\w*|рух\s+є", re.I)),
    ("closed", re.compile(r"перекрит\w*|перекрил\w*|перекрив\w*|закрит\w*|закрил\w*|заборонен\w*|призупинен\w*|зупинен\w*|зупинил\w*|заблокован\w*|не\s+рухається", re.I)),
]


def state_of(s):
    best, pos = None, -1
    for st, rx in RX_STATES:
        for m in rx.finditer(s):
            if m.end() > pos:
                best, pos = st, m.end()
    if best == "open" and re.search(r"частков", s, re.I):
        best = "partial"                                  # "частково відновлено"
    if best == "partial" and re.search(r"повністю|цілком", s, re.I):
        best = "closed"                                   # "повністю обмежено"
    return best


def objects_in(s):
    if RX_ALL.search(s):
        return [oid for oid, _, _ in OBJECTS]
    return [oid for oid, _, rx in OBJECTS if re.search(rx, s, re.I)]


def clauses(text):
    """Повідомлення -> список клауз без частин про об'їзд/вантажівки/майбутні й гіпотетичні перекриття."""
    out = []
    for s in (x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text)):
        if not s or RX_FUTURE.search(s):
            continue
        for c in RX_CLAUSE.split(s):
            m = RX_DETOUR.search(c)
            c = (c[:m.start()] if m else c).strip(" ,:-–—")
            if c and not RX_SKIP.search(c):
                out.append(c)
    return out


def classify(msg):
    """Кожна клауза -> (об'єкт, стан). Без назви мосту в клаузі беремо об'єкти з решти тексту (без об'їздів)."""
    cl = clauses(msg["text"])
    all_objs = objects_in(" ".join(cl))
    ev = []
    for i, c in enumerate(cl):
        st = state_of(c)
        if not st:
            continue
        for oid in objects_in(c) or all_objs:
            ev.append({"obj": oid, "state": st, "ts": msg["ts"], "n": i, "text": c[:200], "url": msg["url"], "src": msg["src"]})
    return ev


def from_rss(url):
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    out = []
    for it in ET.fromstring(get(url).encode("utf-8")).iter("item"):
        title = (it.findtext("title") or "").strip()
        pub = it.findtext("pubDate")
        if not (title and pub):
            continue
        src = (it.findtext("source") or "news").strip()
        title = re.sub(r"\s+[-–—]\s+" + re.escape(src) + r"\s*$", "", title)   # прибрати " - Видання"
        ts = parsedate_to_datetime(pub).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.append({"text": title, "ts": ts, "url": it.findtext("link"), "src": src})
    return out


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
    msgs, diag = [], []

    def run(kind, name, fn):
        try:
            got = fn(); msgs.extend(got)
            newest = max((m["ts"] for m in got), default=None)
            diag.append({"src": name, "ok": True, "n": len(got), "newest": newest})
            print(f"{kind} {name}: повідомлень {len(got)}, найновіше {newest or '-'}")
        except Exception as e:
            diag.append({"src": name, "ok": False, "n": 0, "err": str(e)[:120]})
            print(f"::warning::{kind} {name}: {e}")

    for ch in TELEGRAM: run("tg", "@" + ch, lambda ch=ch: from_telegram(ch))
    for p in WEB: run("web", p, lambda p=p: from_web(p))
    for u in RSS: run("rss", "google-news", lambda u=u: from_rss(u))
    if not msgs:
        print("::error::жодне джерело не повернуло повідомлень - статус не оновлено")
    elif not any(classify(m) for m in msgs):
        print("::warning::повідомлення є, але жодне не схоже на статус мосту - перевірте джерела/регулярки")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pool = {}
    for e in prev.get("events", []) + [e for m in msgs for e in classify(m)]:
        if e["ts"] >= cutoff:
            pool[(e["obj"], e["ts"], e.get("n", 0), e["state"])] = e
    events = sorted(pool.values(), key=lambda e: (e["ts"], e.get("n", 0)), reverse=True)[:200]
    objects = []
    for oid, name, _ in OBJECTS:
        last = next((e for e in events if e["obj"] == oid), None)
        objects.append({"id": oid, "name": name, "state": last["state"] if last else "unknown",
                        "since": last["ts"] if last else None, "url": last["url"] if last else None,
                        "src": last["src"] if last else None})
    notify(prev, objects)
    os.makedirs("data", exist_ok=True)
    json.dump({"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "objects": objects, "events": events, "sources": diag},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("події:", len(events))


if __name__ == "__main__":
    main()
