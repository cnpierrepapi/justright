"""The forecasts. Every number here was fitted on one stretch of history and scored on another; see evidence()."""
import bisect, math
from .market import load

RISK, FUND, MIX, SIGNALS = load("risk_model.json"), load("funding_model.json"), load("mix_study.json"), load("signal_study.json")
DAYS = [1, 3, 7, 14, 30]
EPS = 1e-8


def daily_variance(hours):
    """Hourly candles -> {day: sum of squared hourly moves}, whole days only."""
    out, prev = {}, None
    for h, hi, lo, c, v in hours:
        if prev and h == prev[0] + 1:
            d = out.setdefault(h // 24, [0.0, 0])
            d[0] += math.log(c / prev[1]) ** 2
            d[1] += 1
        prev = (h, c)
    return {d: s * 24 / n for d, (s, n) in out.items() if n >= 20}


def _mean(v, k):
    v = v[-k:]
    return sum(v) / len(v)


class Risk:
    """How much each coin is likely to swing, and how likely a dip or spike of a given size is."""

    def __init__(self, history, now=None):
        self.var = {}
        today = int(now // 86400) if now else None
        for c, h in history.items():
            d = daily_variance(h)
            d = [d[k] for k in sorted(d) if today is None or k < today]     # today is not finished: leave it out
            if len(d) >= 30:
                self.var[c] = d
        base = [c for c in self.var if c not in ("GOLD", "PAXG")]
        self.m7 = _mean([_mean(self.var[c], 7) for c in base], 99) if base else None
        self.m30 = _mean([_mean(self.var[c], 30) for c in base], 99) if base else None

    def swing(self, coin, days):
        """Forecast size of a normal move over `days`, as a fraction (one standard deviation). None if we have no history."""
        v = self.var.get(coin)
        if not v or not self.m7 or days <= 0:
            return None
        x = [1.0] + [math.log(_mean(v, k) + EPS) for k in (1, 7, 30, 90)] + [math.log(self.m7 + EPS), math.log(self.m30 + EPS)]

        def at(h):
            m = RISK["har"][str(h)]
            return math.exp(sum(a * b for a, b in zip(m["coef"], x))) * m["adj"]
        return math.sqrt(_between(days, at) * days)

    def touch(self, coin, side, drop, days):
        """Chance the price touches a level `drop` away, against you, at any moment within `days`."""
        s = self.swing(coin, days)
        if s is None or drop <= 0 or drop >= 1:
            return None
        u = (-math.log(1 - drop) if side == "long" else math.log(1 + drop)) / s

        def at(h):
            t = RISK["dips"][str(h)]
            v, q = t[side], t["q"]
            if u >= v[-1]:
                return (1 - q[-1]) * (v[-1] / u) ** 3       # past the worst we have seen: shrink, never zero
            i = bisect.bisect_right(v, u)
            if i == 0:
                return 1.0
            f = (u - v[i - 1]) / (v[i] - v[i - 1]) if v[i] > v[i - 1] else 0
            return 1 - (q[i - 1] + f * (q[i] - q[i - 1]))
        return max(0.0, min(1.0, _between(days, at)))

    def dip(self, coin, side, days, chance=0.05):
        """The move against you that has this chance of being touched within `days`."""
        lo, hi = 0.0005, 0.95
        if self.swing(coin, days) is None:
            return None
        for _ in range(40):
            m = (lo + hi) / 2
            if self.touch(coin, side, m, days) > chance:
                lo = m
            else:
                hi = m
        return hi


def _between(days, at):
    d = min(max(days, 1), 30)
    j = bisect.bisect_left(DAYS, d)
    if DAYS[j] == d:
        return at(DAYS[j])
    a, b = DAYS[j - 1], DAYS[j]
    w = (d - a) / (b - a)
    return at(a) * (1 - w) + at(b) * w


def funding_guess(now, median_now, days, hist=None, median_week=None):
    """Expected average funding over `days` (% a year, paid by longs) and an 80% range."""
    def at(h):
        m = FUND["horizons"][str(h)]
        if hist and median_week is not None:
            b = m["history"]
            return b[0] + b[1] * now + b[2] * hist["week"] + b[3] * hist["month"] + b[4] * median_now + b[5] * median_week
        b = m["snapshot"]
        return b[0] + b[1] * now + b[2] * median_now
    band = [_between(days, lambda h: FUND["horizons"][str(h)]["band"][i]) for i in (0, 1)]
    g = _between(days, at)
    return g, g + band[0], g + band[1]


def wipeout_distance(leverage):
    """Roughly how far the price must move against you before the venue closes the position."""
    return 0.9 / leverage


def patient_cost_bps(usd, day_volume, day_swing):
    """Square-root law: cost of a trade spread over a day grows with the root of its share of the day's volume (Y = 1)."""
    return day_swing * math.sqrt(usd / day_volume) * 1e4 if day_volume and day_swing else None
