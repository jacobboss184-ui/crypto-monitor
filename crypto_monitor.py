#!/usr/bin/env python3
"""Signal monitor for BTC, ETH, XRP, SOL, ADA perpetuals (OKX public data).
It only sends alerts. It never places trades and needs no exchange API key.
Python 3.9+, no packages to install."""
import json, math, os, sys, time, urllib.request
from datetime import datetime, timezone, timedelta

# ---------------- SETTINGS ----------------
COINS = ["BTC", "ETH", "XRP", "SOL", "ADA"]
STYLES = {
    # max_lev None = up to the exchange maximum for that coin
    "SHORT-TERM":  {"frames": ("5m", "15m"), "max_lev": None, "stop_atr": 1.5},
    "LONGER-TERM": {"frames": ("1H", "4H"),  "max_lev": 5,    "stop_atr": 2.0},
}
REWARD_RISK = 2.0      # target distance = stop distance x this
RISK_PER_TRADE = 0.01  # lose about 1% of account if the stop is hit
MAINT_MARGIN = 0.005   # assumed maintenance margin; check your exchange tier
LIQ_BUFFER = 1.5       # liquidation must be at least 1.5x further than the stop
FEE_ROUND_TRIP = 0.001 # entry + exit fees as a share of position size
STATE_FILE = "state.json"
LOCAL_TZ = timezone(timedelta(hours=10))  # Brisbane
BASE = "https://www.okx.com"

def get_json(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "crypto-monitor"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = json.load(r)
            if body.get("code") != "0":
                raise RuntimeError(body.get("msg"))
            return body["data"]
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))

def candles(coin, bar):
    """Closed candles only, oldest first: (high, low, close)."""
    rows = get_json(f"/api/v5/market/candles?instId={coin}-USDT-SWAP&bar={bar}&limit=300")
    return [(float(r[2]), float(r[3]), float(r[4])) for r in reversed(rows) if r[8] == "1"]

def exchange_max_lev(coin):
    d = get_json(f"/api/v5/public/instruments?instType=SWAP&instId={coin}-USDT-SWAP")
    return int(float(d[0]["lever"]))

def ema(values, n):
    out, k = [values[0]], 2 / (n + 1)
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out

def wilder(values, n):
    avg = sum(values[:n]) / n
    for v in values[n:]:
        avg = (avg * (n - 1) + v) / n
    return avg

def analyse(data):
    """Return (LONG / SHORT / FLAT, price, ATR)."""
    if len(data) < 100:
        raise ValueError("not enough candles")
    close = [c[2] for c in data]
    diffs = [b - a for a, b in zip(close, close[1:])]
    gain = wilder([max(d, 0) for d in diffs], 14)
    loss = wilder([max(-d, 0) for d in diffs], 14)
    rsi = 50.0 if gain + loss == 0 else 100 * gain / (gain + loss)
    macd = [a - b for a, b in zip(ema(close, 12), ema(close, 26))]
    hist = macd[-1] - ema(macd, 9)[-1]
    fast, slow = ema(close, 9)[-1], ema(close, 21)[-1]
    trend = ema(close, 50)[-1]
    tr = [max(h - l, abs(h - pc), abs(l - pc))
          for (h, l, _), pc in zip(data[1:], close)]
    atr, price = wilder(tr, 14), close[-1]
    side = "FLAT"
    if fast > slow and price > trend and hist > 0 and 50 < rsi < 70:
        side = "LONG"
    elif fast < slow and price < trend and hist < 0 and 30 < rsi < 50:
        side = "SHORT"
    return side, price, atr

def plan(side, price, atr, style, exch_max):
    stop_pct = style["stop_atr"] * atr / price
    # highest leverage that still keeps liquidation beyond the stop
    safe = math.floor(1 / (stop_pct * LIQ_BUFFER + MAINT_MARGIN))
    cap = min(exch_max, style["max_lev"] or exch_max)
    lev = max(1, min(safe, cap))
    sign = 1 if side == "LONG" else -1
    stop = price * (1 - sign * stop_pct)
    target = price * (1 + sign * stop_pct * REWARD_RISK)
    margin = min(1.0, RISK_PER_TRADE / (lev * (stop_pct + FEE_ROUND_TRIP)))
    return (f"entry ~{price:.6g} | stop {stop:.6g} ({stop_pct:.2%}) | target {target:.6g}\n"
            f"  leverage {lev}x (exchange max {exch_max}x) | margin {margin:.1%} of account\n"
            f"  at {lev}x: stop loses {lev * stop_pct:.0%} of margin, "
            f"fees cost {lev * FEE_ROUND_TRIP:.1%} of margin")

def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def notify(text):
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return
    req = urllib.request.Request(
        "https://ntfy.sh/" + topic.strip(),
        data=text.replace("**", "").encode(),
        headers={"Title": "Crypto signal", "Priority": "high",
                 "User-Agent": "crypto-monitor"})
    urllib.request.urlopen(req, timeout=20).close()

def run_once():
    state, table, alerts, errors = load_state(), [], [], []
    for coin in COINS:
        try:
            exch_max = exchange_max_lev(coin)
            for name, style in STYLES.items():
                fast_tf, slow_tf = style["frames"]
                fast = analyse(candles(coin, fast_tf))
                slow = analyse(candles(coin, slow_tf))
                # both timeframes must agree
                side = fast[0] if fast[0] == slow[0] else "FLAT"
                table.append(f"| {coin} | {name} | {fast[0]} | {slow[0]} | {side} | {fast[1]:.6g} |")
                key = f"{coin}:{name}"
                if side != "FLAT" and state.get(key) != side:
                    alerts.append((key, side, f"**{coin} {side}** [{name} {fast_tf}+{slow_tf}]\n  "
                                   + plan(side, fast[1], fast[2], style, exch_max)))
                elif side == "FLAT":
                    state[key] = side
        except Exception as e:
            errors.append(f"{coin}: {e}")

    now = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M AEST")
    report = "\n".join([f"## Crypto monitor, {now}",
                        "| Coin | Style | Fast TF | Slow TF | Signal | Price |",
                        "|---|---|---|---|---|---|", *table, "", "### New signals",
                        *([a[2] + "\n" for a in alerts] or ["None"]), *errors])
    print(report)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(report + "\n")
    for key, side, text in alerts:
        try:
            notify(f"{now}\n{text}")
            state[key] = side  # only remember alerts that were delivered
        except Exception as e:
            errors.append(f"alert failed for {key}: {e}")
            print(errors[-1])
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)
    return 1 if errors else 0

if __name__ == "__main__":
    if "--loop" in sys.argv:  # run on your own computer: checks every 60s
        while True:
            run_once()
            time.sleep(60)
    sys.exit(run_once())
