#!/usr/bin/env python3
"""Alerts on MetaMask Perps (Hyperliquid) position gain/loss on margin.
Read-only: needs only your PUBLIC wallet address. Never enter a seed phrase or private key."""
import hashlib, json, os, re, sys, time, urllib.request
from crypto_monitor import notify

STATE_FILE = "positions_state.json"
API = "https://api.hyperliquid.xyz/info"
REARM = 3  # fall this many points below a level before it can alert again

def level(pct):
    """Highest threshold reached, signed: 7, 15, 20, 25, 30 ... (0 = none)."""
    size = round(abs(pct), 6)
    if size < 7:
        return 0
    lv = 7 if size < 15 else int(size // 5) * 5
    return lv if pct > 0 else -lv

def fetch_positions(address):
    req = urllib.request.Request(
        API, data=json.dumps({"type": "clearinghouseState", "user": address}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "crypto-monitor"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return [a["position"] for a in json.load(r)["assetPositions"]]

def check(address, state):
    """Return (new_state, alerts). Each alert is (key, level, text)."""
    new_state, alerts = {}, []
    for p in fetch_positions(address):
        size = float(p["szi"])
        if size == 0:
            continue
        side = "LONG" if size > 0 else "SHORT"
        pct = float(p["returnOnEquity"]) * 100
        key = hashlib.sha256(f"{address}{p['coin']}{side}".encode()).hexdigest()[:16]
        old, lv = state.get(key, 0), level(pct)
        new_state[key] = old
        if lv and (lv * old <= 0 or abs(lv) > abs(old)):
            liq = p.get("liquidationPx")
            alerts.append((key, lv, f"{p['coin']} {side} {p['leverage']['value']}x: {pct:+.1f}% on margin "
                           f"(passed {lv:+d}%)\nentry {p['entryPx']} | liquidation {liq or 'n/a'}"))
        elif old and (abs(pct) < abs(old) - REARM or pct * old < 0):
            new_state[key] = lv
    return new_state, alerts

def run_once():
    address = os.getenv("WALLET_ADDRESS", "").strip().lower()
    if not address:
        print("Position tracking off: WALLET_ADDRESS not set.")
        return 0
    if not re.fullmatch(r"0x[0-9a-f]{40}", address):
        print("WALLET_ADDRESS must be your public address (0x + 40 characters). "
              "If you entered a private key or seed phrase, remove it and move your funds.")
        return 1
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    # Logs are public on a public repo, so never print position details.
    try:
        state, alerts = check(address, state)
        failed = 0
        for key, lv, text in alerts:
            if not os.getenv("NTFY_TOPIC"):
                raise RuntimeError("NTFY_TOPIC not set")
            try:
                notify(text)
                state[key] = lv
            except Exception:
                failed += 1
        with open(STATE_FILE, "w") as f:
            json.dump(state, f)
    except Exception as e:
        print(f"Position check failed ({type(e).__name__}).")
        return 1
    print("Position check complete." if not failed else "Some alerts failed; will retry.")
    return 1 if failed else 0

if __name__ == "__main__":
    if "--loop" in sys.argv:
        while True:
            run_once()
            time.sleep(15)
    sys.exit(run_once())
