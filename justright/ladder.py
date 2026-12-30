"""Every venue becomes the same thing: a ladder of (price in USD after fees, dollars available there).

Order books are ladders already. Pools are turned into ladders from their real on-chain state
(Uniswap v2 x*y=k, v3/v4 concentrated ranges), so the size of a trade never has to leave this machine.
"""
import math


def walk(levels, usd):
    """Fill `usd` dollars going down the ladder. -> (average price, dollars filled, last price touched)."""
    left, qty, last = usd, 0.0, None
    for p, d in levels:
        take = d if d < left else left
        if take > 0:
            qty += take / p
            left -= take
            last = p
        if left <= 1e-9:
            break
    filled = usd - max(left, 0)
    return (filled / qty if qty else None), filled, last


def cost_bps(levels, usd, fair, side):
    """Cost against the fair price in hundredths of a percent. None if the ladder is too short for the size."""
    avg, filled, _ = walk(levels, usd)
    if avg is None or filled < usd * 0.999:
        return None
    return (avg / fair - 1) * 1e4 if side == "buy" else (1 - avg / fair) * 1e4


def max_size(levels, fair, side, limit_bps):
    """Largest trade whose average cost stays under limit_bps. Exact: average cost only rises down the ladder."""
    usd = qty = 0.0
    lim = fair * (1 + limit_bps / 1e4) if side == "buy" else fair * (1 - limit_bps / 1e4)
    good = (lambda p: p <= lim) if side == "buy" else (lambda p: p >= lim)
    for p, d in levels:
        q = d / p
        if good((usd + d) / (qty + q)):
            usd, qty = usd + d, qty + q
            continue
        # take part of this level: (usd + x) / (qty + x/p) = lim
        den = 1 - lim / p
        x = (lim * qty - usd) / den if abs(den) > 1e-15 else 0
        return usd + max(0.0, min(x, d)), False
    return usd, True                       # True: we ran out of ladder, so the real limit is at least this


def book(rows, mult=1.0, fee=0.0, side="buy", rate=1.0):
    """Order book rows [[price, size], ...] -> ladder. mult: coins per contract. rate: USD per quote coin."""
    out = []
    k = (1 + fee) if side == "buy" else (1 - fee)
    for r in rows:
        p, q = (r["px"], r["sz"]) if isinstance(r, dict) and "px" in r else (r["price"], r["size"]) if isinstance(r, dict) else (r[0], r[1])
        p, q = float(p) * rate, float(q) * mult
        if p > 0 and q > 0 and math.isfinite(p) and math.isfinite(q):
            out.append((p * k, p * q * k))
    out.sort(key=lambda x: x[0], reverse=side != "buy")
    return out


STEPS = [0.0] + [1e-5 * 1.12 ** i for i in range(82)]          # price steps, fine near the current price, out to about 8%
STEPS = [s for s in STEPS if s < 0.09]


def v2_ladder(base, quote, fee, side, usd_per_quote):
    """x*y=k pool. base, quote: whole coins in the pool."""
    if base <= 0 or quote <= 0:
        return []
    out, p0, k = [], quote / base, base * quote
    f = 1 / (1 - fee) if side == "buy" else (1 - fee)
    for a, b in zip(STEPS, STEPS[1:]):
        lo, hi = (p0 * (1 + a), p0 * (1 + b)) if side == "buy" else (p0 * (1 - a), p0 * (1 - b))
        dq = abs(math.sqrt(k * hi) - math.sqrt(k * lo))
        db = abs(math.sqrt(k / lo) - math.sqrt(k / hi))
        if db > 0:
            out.append((dq / db * f * usd_per_quote, dq * f * usd_per_quote))
    return out


def v3_ladder(sqrt_p, liquidity, ticks, fee, dec0, dec1, base_is_0, side, usd_per_quote, tick_lo, tick_hi):
    """Concentrated pool. sqrt_p: raw sqrt(token1/token0). ticks: {tick: change in liquidity}. Known only between tick_lo and tick_hi."""
    if liquidity < 0 or sqrt_p <= 0:
        return []
    up = (side == "buy") == base_is_0       # buying token0 pushes the raw price up
    f = 1 / (1 - fee) if side == "buy" else (1 - fee)
    L, s, out = float(liquidity), sqrt_p, []
    tick = math.log(s) * 2 / math.log(1.0001)
    order = sorted(t for t in ticks if t > tick) if up else sorted((t for t in ticks if t <= tick), reverse=True)
    edges = [(1.0001 ** (t / 2), t) for t in order]
    end = 1.0001 ** ((tick_hi if up else tick_lo) / 2)
    grid = [sqrt_p * math.sqrt(1 + x if up else 1 / (1 + x)) for x in STEPS[1:]]
    grid = [g for g in grid if (g < end if up else g > end)] + ([] if (grid[-1] < end if up else grid[-1] > end) else [end])
    i = 0
    for g in grid:
        while True:
            nxt = edges[i][0] if i < len(edges) else None
            cross = nxt is not None and (nxt <= g if up else nxt >= g)
            to = nxt if cross else g
            if L > 0 and to != s:
                a0 = L * abs(1 / s - 1 / to) / 10 ** dec0
                a1 = L * abs(to - s) / 10 ** dec1
                b, q = (a0, a1) if base_is_0 else (a1, a0)
                if b > 0 and q > 0:
                    out.append((q / b * f * usd_per_quote, q * f * usd_per_quote))
            s = to
            if not cross:
                break
            L += ticks[edges[i][1]] if up else -ticks[edges[i][1]]
            i += 1
            if L < -1e-6 * max(1.0, float(liquidity)):
                return out                  # state does not add up from here on: stop rather than guess
            L = max(L, 0.0)
    return out


def merge(ladders, side):
    """Several pools at once: take the cheapest dollars first, wherever they are. levels: (price, dollars, pool name)."""
    m = [(p, d, n) for n, l in ladders for p, d in l]
    m.sort(key=lambda x: x[0], reverse=side != "buy")
    return m


def split(levels, usd):
    """Which pools the best fill uses: {name: dollars}."""
    left, use = usd, {}
    for p, d, n in levels:
        t = min(d, left)
        if t > 0:
            use[n] = use.get(n, 0) + t
            left -= t
        if left <= 1e-9:
            break
    return use
