import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import requests
from bs4 import BeautifulSoup

# 17 Telegram-каналів Запоріжжя (веб-прев'ю)
TG_SOURCES = [
    "https://t.me/s/zaborzp",
    "https://t.me/s/zp_news",
    "https://t.me/s/patrolpolice_zp",
    "https://t.me/s/anatomiya_zp",
    "https://t.me/s/its_zp",
    "https://t.me/s/truexazp",
    "https://t.me/s/zp_now",
    "https://t.me/s/zaporizhzhia_info",
    "https://t.me/s/ivan_fedorov_zp",
    "https://t.me/s/zoda_gov_ua",
    "https://t.me/s/zp_city_council",
    "https://t.me/s/suspilnezaporizhzhia",
    "https://t.me/s/inform_zp",
    "https://t.me/s/ria_m_zp",
    "https://t.me/s/subbota_zp",
    "https://t.me/s/actual_zp",
    "https://t.me/s/zp_live"
]

# 7 новинних сайтів та RSS-стрічок Запоріжжя
WEB_SOURCES = [
    "https://zabor.zp.ua/www/rss.xml",
    "https://061.ua/rss",
    "https://inform.zp.ua/feed/",
    "https://forpost.media/feed/",
    "https://zp.vgorode.ua/rss",
    "https://subbota.ua/feed/",
    "https://actual.today/feed/"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

# Усі 5 мостів Запоріжжя
BRIDGES_CONFIG = {
    "dniproges": {
        "name": "ДніпроГЕС (Гребля)",
        "keywords": [r"дніпрогес", r"днепрогэс", r"гребл", r"плотин"]
    },
    "arched_bridge": {
        "name": "Арковий міст",
        "keywords": [r"арков", r"арочн"]
    },
    "cable_bridge": {
        "name": "Новий вантовий міст",
        "keywords": [r"вантов", r"новий міст", r"новый мост", r"нові мости", r"новые мосты"]
    },
    "preobrazhensky": {
        "name": "Мости Преображенського",
        "keywords": [r"преображенськ", r"преображенск", r"міст преображенського", r"мост преображенского"]
    },
    "beam_bridge": {
        "name": "Балочний міст (Старий Дніпро)",
        "keywords": [r"балочн", r"балков", r"старий дніпро", r"старый днепр", r"бабурк"]
    }
}

CLOSED_PATTERNS = [
    r"перекрит", r"перекрыт", r"закрит", r"закрыт",
    r"рух обмежено", r"движение ограничено", r"обмеження руху",
    r"стоїть", r"стоит", r"пробк", r"затор", r"ускладнен"
]

OPEN_PATTERNS = [
    r"відкрит", r"открыт", r"рух відновлено", r"движение возобновлено",
    r"вільн", r"свободн", r"проїзд є", r"проезд есть", r"рух відкрито"
]


def parse_tg_source(url):
    posts = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return posts
        soup = BeautifulSoup(resp.text, "html.parser")
        messages = soup.find_all("div", class_="tgme_widget_message_wrap")
        for msg in messages[-20:]:
            text_div = msg.find("div", class_="tgme_widget_message_text")
            time_tag = msg.find("time", class_="time")
            if not text_div or not time_tag:
                continue
            dt_str = time_tag.get("datetime")
            if not dt_str:
                continue
            dt = datetime.fromisoformat(dt_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            posts.append({
                "text": text_div.get_text(separator=" ").lower(),
                "time": dt
            })
    except Exception:
        pass
    return posts


def parse_web_source(url):
    posts = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return posts
        soup = BeautifulSoup(resp.content, "xml")
        items = soup.find_all("item")[:20]
        for item in items:
            title = item.find("title").get_text(strip=True) if item.find("title") else ""
            desc = item.find("description").get_text(strip=True) if item.find("description") else ""
            pub_date = item.find("pubDate").get_text(strip=True) if item.find("pubDate") else ""
            if not pub_date:
                continue
            try:
                dt = parsedate_to_datetime(pub_date)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            full_text = f"{title} {desc}".lower()
            posts.append({
                "text": full_text,
                "time": dt
            })
    except Exception:
        pass
    return posts


def fetch_all_messages():
    all_posts = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        tg_futures = [executor.submit(parse_tg_source, u) for u in TG_SOURCES]
        web_futures = [executor.submit(parse_web_source, u) for u in WEB_SOURCES]
        for f in tg_futures + web_futures:
            all_posts.extend(f.result())

    # Сортуємо всі повідомлення з 24 джерел суворо за часом (найновіші зверху)
    all_posts.sort(key=lambda x: x["time"], reverse=True)
    return all_posts


def determine_bridge_status(posts, bridge_key, old_bridges):
    cfg = BRIDGES_CONFIG[bridge_key]
    matched_signals = []

    for post in posts:
        if any(re.search(kw, post["text"]) for kw in cfg["keywords"]):
            is_closed = any(re.search(p, post["text"]) for p in CLOSED_PATTERNS)
            is_open = any(re.search(p, post["text"]) for p in OPEN_PATTERNS)

            if is_closed and not is_open:
                matched_signals.append(("closed", post["time"]))
            elif is_open and not is_closed:
                matched_signals.append(("open", post["time"]))

    prev_data = old_bridges.get(bridge_key, {})
    prev_status = prev_data.get("status", "unknown")
    confirmed_status = prev_status
    note = "Очікування підтвердження (потрібно 2 збіги поспіль)"

    # Беремо 2 найновіші за часом повідомлення по конкретному мосту
    if len(matched_signals) >= 2:
        latest_1_state, latest_1_time = matched_signals[0]
        latest_2_state, latest_2_time = matched_signals[1]

        if latest_1_state == latest_2_state:
            confirmed_status = latest_1_state
            note = "Статус підтверджено за 2 останніми повідомленнями"
        else:
            note = "Останні 2 повідомлення суперечать одне одному — збережено попередній статус"
    elif len(matched_signals) == 1 and prev_status == "unknown":
        confirmed_status = matched_signals[0][0]
        note = "Попередній статус (очікується друге підтвердження)"

    return {
        "name": cfg["name"],
        "status": confirmed_status,
        "note": note
    }


def main():
    try:
        with open("status.json", "r", encoding="utf-8") as f:
            old_json = json.load(f)
            old_bridges = old_json.get("bridges", {})
    except FileNotFoundError:
        old_bridges = {}

    posts = fetch_all_messages()

    # Київський час (UTC+2 / UTC+3)
    kyiv_tz = timezone(timedelta(hours=2))
    now_str = datetime.now(kyiv_tz).strftime("%d.%m.%Y %H:%M")

    result = {
        "updated_at": now_str,
        "bridges": {}
    }

    for key in BRIDGES_CONFIG:
        result["bridges"][key] = determine_bridge_status(posts, key, old_bridges)

    with open("status.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
