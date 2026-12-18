NEG_WINDOW = re.compile(r"(?:^|[\s,;(])не(?:\s+(?:було|буде|є|вже|зовсім|повністю))?\s*$")
RETRY_CODES = {408, 429, 500, 502, 503, 504}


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
