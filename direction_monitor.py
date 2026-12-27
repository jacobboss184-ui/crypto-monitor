#!/usr/bin/env python3
"""Daily and weekly direction from 10 chart patterns, sent to ntfy as arrows.
A pattern counts only after price breaks out of it on high volume. If no pattern is found
(or patterns disagree) the arrow follows the price slope and is marked *."""
import sys
from crypto_monitor import COINS, get_json
from news_monitor import send

# name: (timeframe, number of candles)
VIEWS = {
    "DAILY":  [("30m", 48), ("1H", 24)],   # past 24 hours
    "WEEKLY": [("1H", 72), ("4H", 18)],    # past 72 hours
}
UP, DOWN = "\U0001F7E2\u2B06\uFE0F", "\U0001F534\u2B07\uFE0F"
# Detectors below look for DOWN patterns. Run on an upside-down chart,
# the same code finds the matching UP pattern.
MIRROR = {"head and shoulders": "inverse head and shoulders",
          "double top": "double bottom", "triple top": "triple bottom",
          "ascending wedge": "descending wedge",
          "ascending flag": "descending flag"}

def ohlcv(coin, bar):
    """Closed candles, oldest first: (high, low, close, volume)."""
    rows = get_json(f"/api/v5/market/candles?instId={coin}-USDT-SWAP&bar={bar}&limit=300")
    return [(float(r[2]), float(r[3]), float(r[4]), float(r[5]))
            for r in reversed(rows) if r[8] == "1"]

def volume_ok(data, recent=3):
    """A recent candle traded at least 1.5x the average of the 20 before it."""
    base = [c[3] for c in data[-20 - recent:-recent]]
    return max(c[3] for c in data[-recent:]) >= 1.5 * sum(base) / len(base)

def big_trend(data_4h):
    """+1 if price is above its 200-candle average on the 4h chart, else -1."""
    closes = [c[2] for c in data_4h[-200:]]
    if len(closes) < 200:
        raise ValueError("not enough candles")
    return 1 if closes[-1] >= sum(closes) / 200 else -1

def mirror(data):
    return [(-low, -high, -close) for high, low, close in data]

def atr(data):
    tr = [max(h - l, abs(h - p[2]), abs(l - p[2]))
          for p, (h, l, _) in zip(data, data[1:])]
    return sum(tr) / len(tr)

def fit(points):
    """Least-squares line through (x, y) points: slope, intercept."""
    n = len(points)
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    spread = sum((x - mx) ** 2 for x, _ in points)
    slope = sum((x - mx) * (y - my) for x, y in points) / spread
    return slope, my - slope * mx

def pivots(data, k=2):
    """Alternating swing highs and lows: [index, 'H' or 'L', price]."""
    out = []
    for i in range(k, len(data) - k):
        window = data[i - k:i + k + 1]
        for kind, col, best, sign in (("H", 0, max, 1), ("L", 1, min, -1)):
            price = data[i][col]
            if price != best(c[col] for c in window):
                continue
            if out and out[-1][1] == kind:
                if (price - out[-1][2]) * sign > 0:
                    out[-1] = [i, kind, price]
            else:
                out.append([i, kind, price])
    return out

def reversals(data):
    """Head and shoulders, triple top, double top."""
    piv, a, close = pivots(data), atr(data), data[-1][2]
    if piv and piv[-1][1] == "L":
        piv = piv[:-1]
    def valid(tops, neck):
        after = [c[0] for c in data[tops[-1][0] + 1:]]
        return (close < neck and min(p[2] for p in tops) - neck >= 1.5 * a
                and max(after, default=close) <= max(p[2] for p in tops))
    if len(piv) >= 5:
        tops, lows = piv[-5::2], piv[-4::2]
        left, head, right = (p[2] for p in tops)
        neck = min(p[2] for p in lows)
        if (head - max(left, right) > a and abs(left - right) <= 1.5 * a
                and valid([tops[0], tops[2]], neck)):
            return "head and shoulders"
        if max(left, head, right) - min(left, head, right) <= a and valid(tops, neck):
            return "triple top"
    if len(piv) >= 3:
        tops, neck = [piv[-3], piv[-1]], piv[-2][2]
        if abs(tops[0][2] - tops[1][2]) <= a and valid(tops, neck):
            return "double top"
    return None

def wedge(data):
    """Rising, narrowing range that price has broken below."""
    piv, a, last = pivots(data), atr(data), len(data) - 1
    highs = [(i, p) for i, kind, p in piv if kind == "H"][-3:]
    lows = [(i, p) for i, kind, p in piv if kind == "L"][-3:]
    if len(highs) < 2 or len(lows) < 2:
        return None
    hs, hi = fit(highs)
    ls, li = fit(lows)
    start = max(highs[0][0], lows[0][0])
    width_start = (hs - ls) * start + hi - li
    width_end = (hs - ls) * last + hi - li
    if (hs > 0 and ls > hs and 0 < width_end < 0.75 * width_start
            and data[-1][2] < ls * last + li - 0.25 * a):
        return "ascending wedge"
    return None

def flag(data):
    """Sharp fall, small upward-sloping channel, then a break downward."""
    a = atr(data)
    for n in range(5, 13):
        if len(data) < n + 9:
            break
        pole, body = data[-n - 9:-n - 1], data[-n - 1:-1]
        drop = pole[0][2] - pole[-1][2]
        if drop < 3 * a:
            continue
        hs, _ = fit([(i, c[0]) for i, c in enumerate(body)])
        ls, li = fit([(i, c[1]) for i, c in enumerate(body)])
        height = max(c[0] for c in body) - min(c[1] for c in body)
        if (hs > 0 and ls > 0 and abs(hs - ls) * n <= 1.5 * a
                and height <= 0.6 * drop and data[-1][2] < ls * n + li):
            return "ascending flag"
    return None

def find_patterns(data):
    """Return [(name, +1 up or -1 down)] for one chart."""
    found = []
    for detect in (reversals, wedge, flag):
        name = detect(data)
        if name:
            found.append((name, -1))
        name = detect(mirror(data))
        if name:
            found.append((MIRROR[name], 1))
    return found

def direction(charts, confirmed):
    """charts: list of (timeframe, candle list). Returns (+1/-1, patterns found)."""
    votes, names = 0, []
    for tf, data in charts:
        # a breakout only counts when volume backs it
        found = find_patterns(data) if tf in confirmed else []
        total = sum(v for _, v in found)
        votes += (total > 0) - (total < 0)
        names += [f"{tf} {name}" for name, _ in found]
    if votes:
        return (1 if votes > 0 else -1), names
    hourly = dict(charts)["1H"]
    slope, _ = fit([(i, c[2]) for i, c in enumerate(hourly)])
    return (1 if slope >= 0 else -1), []

def run_once():
    failed = 0
    for view, frames in VIEWS.items():
        lines = []
        for coin in COINS:
            try:
                charts = []
                confirmed = set()
                for tf, count in frames:
                    full = ohlcv(coin, tf)
                    if len(full) < count:
                        raise ValueError("not enough candles")
                    charts.append((tf, [c[:3] for c in full[-count:]]))
                    if volume_ok(full):
                        confirmed.add(tf)
                way, names = direction(charts, confirmed)
                against = way != big_trend(ohlcv(coin, "4H"))
                mark = ("" if names else " *") + (" (!)" if against else "")
                lines.append(f"{coin} {UP if way > 0 else DOWN}{mark}")
                print(view, coin, "up" if way > 0 else "down", names or "price slope")
            except Exception as e:
                lines.append(f"{coin} no data")
                failed = 1
                print(view, coin, f"failed ({type(e).__name__})")
        try:
            note = "\n* no clear pattern, price slope only" if any("*" in l for l in lines) else ""
            if any("(!)" in l for l in lines):
                note += "\n(!) against the bigger 4h trend"
            send("\n".join(lines) + note, f"{view.title()} direction")
        except Exception as e:
            failed = 1
            print(f"{view} alert failed ({type(e).__name__})")
    return failed

if __name__ == "__main__":
    sys.exit(run_once())
