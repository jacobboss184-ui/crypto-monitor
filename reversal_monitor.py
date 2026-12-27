#!/usr/bin/env python3
"""Hourly check for possible reversals, sent to ntfy.
Uses volume-confirmed patterns, the 4h 200 average, 7-day high/low breaks
and funding rates. Each condition alerts once, then stays quiet until it
has been gone for 24 hours."""
import json, sys, time
from crypto_monitor import COINS, get_json
from direction_monitor import (ohlcv, volume_ok, big_trend, mirror,
                               reversals, wedge, MIRROR, UP, DOWN)
from news_monitor import send

STATE_FILE = "reversal_state.json"
LEVEL_CANDLES = 168      # 7 days of 1h candles
CROWDED_FUNDING = 0.0005 # 0.05% per 8 hours
QUIET_HOURS = 24

def funding(coin):
    """Funding rate scaled to 8 hours."""
    d = get_json(f"/api/v5/public/funding-rate?instId={coin}-USDT-SWAP")[0]
    hours = (int(d["nextFundingTime"]) - int(d["fundingTime"])) / 3600000
    return float(d["fundingRate"]) * 8 / (hours or 8)

def check(coin):
    """Return [(key, message)] for conditions that are true now."""
    hourly, four = ohlcv(coin, "1H"), ohlcv(coin, "4H")
    if len(hourly) <= LEVEL_CANDLES:
        raise ValueError("not enough candles")
    trend = big_trend(four)
    rate = funding(coin)
    price = hourly[-1][2]
    signals = []  # (key, direction, reason)

    for tf, data in (("1h", hourly), ("4h", four)):
        if not volume_ok(data):
            continue
        chart = [c[:3] for c in data[-72:]]
        for detect in (reversals, wedge):
            name = detect(chart)
            if name:
                signals.append((f"{tf} {name}", -1, f"{tf} {name}, high volume"))
            name = detect(mirror(chart))
            if name:
                signals.append((f"{tf} {MIRROR[name]}", 1, f"{tf} {MIRROR[name]}, high volume"))

    before = hourly[-LEVEL_CANDLES - 1:-1]
    if volume_ok(hourly, recent=1):
        if price > max(c[0] for c in before) and trend < 0:
            signals.append(("high break", 1, "broke 7-day high against the trend, high volume"))
        if price < min(c[1] for c in before) and trend > 0:
            signals.append(("low break", -1, "broke 7-day low against the trend, high volume"))

    out = []
    for key, way, reason in signals:
        text = (f"{coin} {UP if way > 0 else DOWN} possible reversal\n{reason}\n"
                f"price {price:.6g} | {'with' if way == trend else 'against'} 4h 200 average")
        if rate * way <= -CROWDED_FUNDING:
            text += f"\nfunding {rate:+.3%}: other side is crowded"
        out.append((f"{coin}:{key}:{way}", text))

    if abs(rate) >= CROWDED_FUNDING:
        way = -1 if rate > 0 else 1
        side = "longs" if rate > 0 else "shorts"
        out.append((f"{coin}:funding:{way}",
                    f"{coin} {UP if way > 0 else DOWN} reversal risk\n"
                    f"{side} are crowded (funding {rate:+.3%})\nprice {price:.6g}"))
    return out

def run_once():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    now, failed, sent = time.time(), 0, 0
    for coin in COINS:
        try:
            for key, text in check(coin):
                if now - state.get(key, 0) >= QUIET_HOURS * 3600:
                    send(text, "Reversal watch")
                    sent += 1
                state[key] = now
        except Exception as e:
            failed = 1
            print(f"{coin} failed ({type(e).__name__})")
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)
    print(f"Reversal check complete: {sent} alerts.")
    return failed

if __name__ == "__main__":
    if "--loop" in sys.argv:
        while True:
            run_once()
            time.sleep(3600)
    sys.exit(run_once())
