"""What can be known about prices on QWAP, tested on the testnet's own history (studies/qwap_history.py and qwap_keeper.py fetch it).

Question 1: what is each pool's fair price? Three candidates, scored on how well they say where the price will be an hour later.
Question 2: when a pool is off its fair price, what happens next? A table made on the first half of the month, scored on the second.
Question 3: does the last hour's direction say anything more? Question 4: can the next reset be timed? Question 5: what does a pool earn its owners?
Question 6: does advice to wait an hour save anything?
Writes justright/data/qwap_study.json. Run: python studies/qwap.py"""
import json, pathlib
import numpy as np
ROOT = pathlib.Path(__file__).parents[1]
d = json.loads((ROOT / "research/hist/qwap.json").read_text())
N, S, ANCHOR = d["pools"], d["scale"], 0.5
t = np.array([r[0] for r in d["rows"]])
R = np.array([[[v[0] * S[j][0], v[1] * S[j][1]] if v and v[0] and v[1] else [np.nan] * 2 for j, v in enumerate(r[1])] for r in d["rows"]])
keep = t > t[0] + 2 * 86400                     # the opening days, when pools were still being set to market prices, are left out
t, R = t[keep], R[keep]
out = {c: np.array([d["outside"][c].get(str(int(x) // 300 * 300), np.nan) for x in t]) for c in ("ETH", "BTC")}


def price(a, b):
    j = N.index(f"{a}/{b}") if f"{a}/{b}" in N else N.index(f"{b}/{a}")
    p = R[:, j, 1] / R[:, j, 0]
    return p if f"{a}/{b}" in N else 1 / p


one = np.ones(len(t))
says = dict(usdc=price("WQMS", "USDC"), usdt=price("WQMS", "USDT"), eth=out["ETH"] / price("WETH", "WQMS"), btc=out["BTC"] / price("WBTC", "WQMS"))      # QMS in dollars, four ways
POOL = {"WQMS/USDC": (price("WQMS", "USDC"), lambda q: q), "WQMS/USDT": (price("WQMS", "USDT"), lambda q: q), "WETH/WQMS": (price("WETH", "WQMS"), lambda q: out["ETH"] / q),
        "WBTC/WQMS": (price("WBTC", "WQMS"), lambda q: out["BTC"] / q), "WETH/WBTC": (price("WETH", "WBTC"), lambda q: out["ETH"] / out["BTC"])}
W = 6                                            # an hour, in ten-minute steps
near = lambda w: (t[w:] - t[:-w]) < w * 600 * 1.3
half = lambda n: (np.arange(n) < n // 2)

# 1. which fair price is right: miss an hour later, in hundredths of a percent, second half of the month only
fairs = {"QMS at $0.50, outside prices for the rest": 0.5 * one, "its own deepest pool (what version 0.1.0 used)": says["usdc"], "middle of the four QMS pools": np.nanmedian(np.array(list(says.values())), axis=0)}
q1 = {}
for name, q in fairs.items():
    q1[name] = {}
    for p, (v, f) in POOL.items():
        e = np.abs(v[W:] / f(q)[:-W] - 1)[near(W) & ~half(len(t) - W)]
        q1[name][p] = round(float(np.nanmean(e)) * 1e4, 1)
    q1[name]["average"] = round(float(np.mean(list(q1[name].values()))), 1)

# 2. gap now -> gap later, by size of gap. 'dollar' pools drift one way (people sell QMS), 'moving' pools follow ETH and BTC
EDGE = [-9, -0.45, -0.35, -0.25, -0.15, -0.05, 0.05, 0.15, 0.25, 0.35, 0.45, 9]
KIND = {"dollar": ["WQMS/USDC", "WQMS/USDT"], "moving": ["WETH/WQMS", "WBTC/WQMS", "WETH/WBTC"]}
q2, score, miss = {}, {}, {}
for k, ps in KIND.items():
    for w, lab in ((1, "10min"), (W, "1h"), (36, "6h")):
        a, z, h = [], [], []
        for p in ps:
            v, f = POOL[p]
            g = (v / f(0.5 * one) - 1) * 100
            ok = np.isfinite(g[:-w]) & np.isfinite(g[w:]) & near(w)
            a.append(g[:-w][ok]), z.append(g[w:][ok]), h.append(half(len(g) - w)[ok])
        a, z, h = map(np.concatenate, (a, z, h))
        b = np.digitize(a, EDGE) - 1
        rows, guess = [], np.full(len(a), np.nan)
        for i in range(len(EDGE) - 1):
            m1, m2 = (b == i) & h, (b == i) & ~h
            if m1.sum() >= 40:
                guess[m2] = z[m1].mean()
            if (b == i).sum() >= 40:
                s = b == i
                rows.append(dict(gap_from=EDGE[i], gap_to=EDGE[i + 1], share_of_time=round(float(s.mean()), 3), later=round(float(z[s].mean()), 3), reset=round(float((np.abs(z[s]) < np.abs(a[s]) / 2).mean()), 2), cases=int(s.sum())))
        ok = ~h & np.isfinite(guess)
        miss.setdefault(lab, []).append((np.abs(z - guess)[ok], np.abs(z - a)[ok], np.abs(z)[ok]))
        stay, none = np.mean((z - a)[ok] ** 2), np.mean(z[ok] ** 2)
        q2.setdefault(k, {})[lab] = rows
        score.setdefault(k, {})[lab] = dict(better_than_no_change=round(float(1 - np.mean((z - guess)[ok] ** 2) / stay), 3), better_than_fully_closed=round(float(1 - np.mean((z - guess)[ok] ** 2) / none), 3), cases=int(ok.sum()))

# the same yardstick as question 1, for all pools together
q1b = {lab: {n: round(float(np.concatenate([x[i] for x in v]).mean()) * 100, 1) for i, n in enumerate(("the table", "no change", "back at fair"))} for lab, v in miss.items()}

# 3. does direction add anything once the gap is known? t over 3 in both halves would be needed
q3 = {}
for p, (v, f) in POOL.items():
    g = np.log(v / f(0.5 * one))
    x1, x2, y = g[W:-W], (g[W:] - g[:-W])[:-W], g[2 * W:] - g[W:-W]
    y, x1, x2 = y[::W], x1[::W], x2[::W]
    r = []
    for s in (slice(0, len(y) // 2), slice(len(y) // 2, None)):
        ok = np.isfinite(y[s]) & np.isfinite(x1[s]) & np.isfinite(x2[s])
        X = np.c_[np.ones(ok.sum()), x1[s][ok], x2[s][ok]]
        b, *_ = np.linalg.lstsq(X, y[s][ok], rcond=None)
        e = y[s][ok] - X @ b
        r.append(round(float(b[2] / np.sqrt(e @ e / (len(e) - 3) * np.linalg.inv(X.T @ X)[2, 2])), 1))
    q3[p] = r

# 4. can the time to the next reset be told? In the dollar pools people mostly sell QMS, so the price slides at a steady pace until the keeper acts
q4 = {}
for p in KIND["dollar"]:
    g = (POOL[p][0] / ANCHOR - 1) * 100
    snaps = np.where((np.diff(g) > 0.3))[0] + 1                 # readings where the price jumped back up
    said, was = [], []
    for a, b in zip(snaps, snaps[1:]):
        for i in range(a + W, b - 1):                          # from one hour after a reset
            pace = (g[a] - g[i]) / (t[i] - t[a]) * 3600         # percent an hour since that reset
            if pace > 0 and np.isfinite(pace):
                said.append(min((0.5 + g[i]) / pace, 48)), was.append((t[b] - t[i]) / 3600)
    said, was = np.array(said), np.array(was)
    k = slice(len(said) // 2, None)
    q4[p] = dict(resets=len(snaps), hours_between=round(float(np.median(np.diff(t[snaps]) / 3600)), 1), usual_miss_hours=round(float(np.median(np.abs(said[k] - was[k]))), 1), miss_if_always_saying_the_average=round(float(np.median(np.abs(np.median(was[:len(was) // 2]) - was[k]))), 1), cases=len(said[k]))

# 5. what a pool earns its owners each year, per share, against what price moves cost them: (yearly swing)^2 / 8 (Milionis et al. 2022)
keeper = json.loads((ROOT / "research/hist/qwap_keeper.json").read_text())
yr = (t[-1] - t[0]) / (365 * 86400)
q5 = {}
for p, (v, f) in POOL.items():
    n = p if p in keeper["fees_pct_year"] else "/".join(reversed(p.split("/")))
    q5[p] = dict(fees_pct_year=keeper["fees_pct_year"][n], lost_to_price_moves_pct_year=round(float(np.nansum(np.diff(np.log(f(0.5 * one))) ** 2) / yr / 8 * 100), 2))
# 6. 'wait an hour' advice, scored on the second half with a table made on the first: what waiting saved (+) or cost (-), in hundredths of a percent
q6 = {}
for k, ps in KIND.items():
    saved = {3: [], 8: [], 15: []}
    for p in ps:
        v, f = POOL[p]
        g = (v / f(0.5 * one) - 1) * 100
        real = np.log(v[W:] / v[:-W]) * 1e4                     # what the pool's own price did
        ok, h, a = near(W) & np.isfinite(g[W:]) & np.isfinite(g[:-W]), half(len(g) - W), g[:-W]
        b = np.digitize(a, EDGE) - 1
        for i in range(len(EDGE) - 1):
            m1, m2 = (b == i) & h & ok, (b == i) & ~h & ok
            if m1.sum() < 40 or not m2.any():
                continue
            move = (g[W:][m1].mean() - a[m1].mean()) * 100      # expected change of the gap, in bps
            for lim in saved:
                if abs(move) >= lim:                            # price expected down: buyers wait. Expected up: sellers wait
                    saved[lim] += list(np.sign(move) * real[m2])
    q6[k] = {str(lim): dict(times=len(x), saved_bps=round(float(np.mean(x)), 1), helped=round(float(np.mean(np.array(x) > 0)), 2)) for lim, x in saved.items() if x}

wide = np.concatenate([np.abs(POOL[p][0] / POOL[p][1](0.5 * one) - 1) for p in KIND["moving"]])
res = dict(from_day=int(t[0]), to_day=int(t[-1]), readings=len(t), anchor=ANCHOR, band_pct=0.5, fair_price_miss_bps_1h=q1, forecast_miss_bps=q1b, table=q2, score=score, direction_t=q3, next_reset=q4, waiting=q6, owning_a_pool=q5, keeper=keeper["summary"], gap_over_round_trip_fee=round(float(np.nanmean(wide > 0.00603)), 4))
(ROOT / "justright/data/qwap_study.json").write_text(json.dumps(res, separators=(",", ":")))
print(json.dumps({k: v for k, v in res.items() if k != "table"}, indent=1))
for k, v in q2.items():
    for lab in ("10min", "1h"):
        print(k, lab, *[f"[{r['gap_from']:+}..{r['gap_to']:+}] {r['share_of_time']:.0%} -> {r['later']:+.2f} reset {r['reset']:.0%}" for r in v[lab]], sep="\n   ")
