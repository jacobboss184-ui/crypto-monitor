#!/usr/bin/env python3
"""Sends new BTC, ETH, XRP, SOL and ADA headlines to ntfy."""
import json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime

FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
]
COINS = {
    "BTC": r"\b(?i:bitcoin|btc)\b",
    "ETH": r"\b(?i:ethereum|ether|eth)\b",
    "XRP": r"\b(?i:xrp|ripple)\b",
    "SOL": r"\b((?i:solana)|SOL)\b",
    "ADA": r"\b((?i:cardano)|ADA)\b",
}
STATE_FILE = "news_state.json"
MAX_ALERTS = 15       # per run
MAX_AGE_HOURS = 6     # ignore older stories

def read_feed(url):
    """Return [(title, link, unix_time)] for stories in an RSS feed."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 crypto-monitor"})
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read())
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip().split("?")[0]
        try:
            date = parsedate_to_datetime(item.findtext("pubDate"))
            if date.tzinfo is None:  # no zone given means UTC
                date = date.replace(tzinfo=timezone.utc)
            when = date.timestamp()
        except (TypeError, ValueError):
            continue
        if title and link.startswith("https://"):
            out.append((title, link, when))
    return out

def send(text, title="Crypto news"):
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        raise RuntimeError("NTFY_TOPIC not set")
    req = urllib.request.Request(
        "https://ntfy.sh/" + topic, data=text.encode(),
        headers={"Title": title, "User-Agent": "crypto-monitor"})
    urllib.request.urlopen(req, timeout=20).close()

def run_once():
    stories, working = [], 0
    for url in FEEDS:
        try:
            stories += read_feed(url)
            working += 1
        except Exception as e:
            print(f"Feed failed: {url} ({type(e).__name__})")
    if not working:
        return 1
    try:
        with open(STATE_FILE) as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = None
    first_run = seen is None
    seen = seen or []
    known = set(seen)  # holds links and titles, so a story is never sent twice
    new = []
    for title, link, when in sorted(stories, key=lambda s: s[2]):
        coins = [c for c, pattern in COINS.items() if re.search(pattern, title)]
        name = "title:" + " ".join(re.findall(r"\w+", title.lower()))
        if not coins or link in known or name in known:
            continue
        if time.time() - when < MAX_AGE_HOURS * 3600:
            known.update([link, name])
            new.append(([link, name], f"{', '.join(coins)}: {title}\n{link}"))
    try:
        if first_run:  # don't flood the phone with old headlines
            send("News alerts are on for BTC, ETH, XRP, SOL and ADA.")
            seen += [k for keys, _ in new for k in keys]
        else:
            for keys, text in new[:MAX_ALERTS]:
                send(text)
                seen += keys
    except Exception as e:
        print(f"News alert failed ({type(e).__name__}).")
        if first_run:
            return 1
        failed = 1
    else:
        failed = 0
    with open(STATE_FILE, "w") as f:
        json.dump(seen[-3000:], f)
    print(f"News check complete: {len(new)} new matching headlines.")
    return failed

if __name__ == "__main__":
    if "--loop" in sys.argv:
        while True:
            run_once()
            time.sleep(3600)
    sys.exit(run_once())
