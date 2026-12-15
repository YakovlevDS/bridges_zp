import json
import sys
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

CHANNEL = "zoda_gov_ua"
URL = f"https://t.me/s/{CHANNEL}"
OUT = "data.json"


def fetch():
    r = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        timeout=30,
    )
    r.raise_for_status()
    return r.text


def parse(html):
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    for wrap in soup.select(".tgme_widget_message"):
        post_id = wrap.get("data-post", "")
        text_el = wrap.select_one(".tgme_widget_message_text")
        time_el = wrap.select_one("time")
        link_el = wrap.select_one("a.tgme_widget_message_date")
        posts.append({
            "id": post_id,
            "text": text_el.get_text("\n", strip=True) if text_el else "",
            "date": time_el.get("datetime") if time_el else None,
            "url": link_el.get("href") if link_el else None,
        })
    return posts


def main():
    try:
        posts = parse(fetch())
    except Exception as e:
        print(f"Помилка запиту: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Знайдено постів: {len(posts)}")
    if not posts:
        print("0 постів: Telegram, ймовірно, заблокував IP. Дані не оновлено.", file=sys.stderr)
        sys.exit(1)

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(
            {"updated": datetime.now(timezone.utc).isoformat(), "posts": posts},
            f,
            ensure_ascii=False,
            indent=2,
        )


if __name__ == "__main__":
    main()
