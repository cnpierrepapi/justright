"""Can we guess what holding a futures position will cost next week, and does choosing the venue by that guess beat always using one venue?"""
import json, numpy as np, pathlib, sys, itertools
B = pathlib.Path(__file__).parents[1]; F = json.load(open(B / "research/hist/fund_Binance.json"))
hl = B / "research/hist/fund_Hyperliquid.json"
if hl.exists(): F.update(json.load(open(hl)))
VEN = sorted(F); coins = sorted(set.union(*(set(F[v]) for v in VEN))); d1 = max(x[-1][0] for v in VEN for x in F[v].values() if x) // 24; d0 = d1 - 330; T = d1 - d0
A = np.full((len(VEN), len(coins), T), np.nan)              # funding paid by longs, % a year, each day
for i, v in enumerate(VEN):
    for j, c in enumerate(coins):
        x = np.array(F[v].get(c) or [[0, 0]], float); day = (x[:, 0] // 24).astype(int) - d0; n = np.bincount(day[day >= 0], minlength=T + 1)[:T]; s = np.bincount(day[day >= 0], x[day >= 0, 1], minlength=T + 1)[:T]
        full = 24 if v in ("dYdX", "Hyperliquid") else 3; A[i, j] = np.where(n >= full * .8, s * 36500, np.nan)
print("venues", VEN, "coins", len(coins), "days", T, "filled", {v: f"{np.mean(~np.isnan(A[i])):.0%}" for i, v in enumerate(VEN)})
A = np.clip(A, -400, 400); med = np.nanmedian(A, 0)
def back(x, k): return np.stack([np.nanmean(x[..., max(0, t - k + 1):t + 1], -1) for t in range(T)], -1)
import warnings; warnings.simplefilter("ignore")
f1, f7, f30, m1, m7 = A, back(A, 7), back(A, 30), np.broadcast_to(med, A.shape), np.broadcast_to(back(med, 7), A.shape); out = {}
cut = int(T * .6)
def fit(X, y): X = np.column_stack([np.ones(len(X)), X]); return np.linalg.solve(X.T @ X + 1e-6 * len(X) * np.eye(X.shape[1]), X.T @ y)
ap = lambda b, X: np.column_stack([np.ones(len(X)), X]) @ b
for h in (1, 3, 7, 14, 30):
    Y = np.full(A.shape, np.nan)
    for t in range(T - h): Y[..., t] = np.nanmean(A[..., t + 1:t + 1 + h], -1)
    XF = np.stack([f1, f7, f30, m1, m7], -1); ok = ~np.isnan(XF).any(-1) & ~np.isnan(Y); tt = np.arange(T); tr = ok & (tt < cut - h) & (tt >= 30); te = ok & (tt >= cut)
    bf, bs = fit(XF[tr], Y[tr]), fit(XF[tr][:, [0, 3]], Y[tr]); y = Y[te]; X = XF[te]
    P = {"history model": ap(bf, X), "snapshot model": ap(bs, X[:, [0, 3]]), "today's rate goes on": X[:, 0], "last week goes on": X[:, 1], "always 11%/yr": np.full(len(y), 10.95), "zero": np.zeros(len(y))}
    mae = {k: np.abs(y - p).mean() for k, p in P.items()}; err = y - P["snapshot model"]
    print(f"next {h}d: average miss in %/yr: " + " | ".join(f"{k} {v:.1f}" for k, v in sorted(mae.items(), key=lambda z: z[1])), f"| tests {len(y)}")
    al = ok & (tt >= 30); bs2, bf2 = fit(XF[al][:, [0, 3]], Y[al]), fit(XF[al], Y[al])
    out[h] = dict(snapshot=bs2.round(4).tolist(), history=bf2.round(4).tolist(), miss={k: round(float(v), 2) for k, v in mae.items()}, band=[round(float(q), 1) for q in np.quantile(err, [.1, .9])], tests=int(len(y)))
    if h == 7: keep = (bs, bf, Y, XF)
# the venue-choice rule, judged on days it was not fitted on, one decision a week per coin and direction
fee = {"Binance": 5, "Bybit": 5.5, "dYdX": 5, "Aster": 4, "Hyperliquid": 4.5}; bs, bf, Y, XF = keep; W = {k: [] for k in ("rule", "rule+history", "best possible", "average venue", "today's cheapest", *VEN)}
wkid = []
for t in range(cut, T - 8, 7):
    for j in range(len(coins)):
        i = [k for k in range(len(VEN)) if not np.isnan(XF[k, j, t]).any() and not np.isnan(Y[k, j, t])]
        if len(i) < 3: continue
        for s in (1, -1):
            wkid.append(t); real = np.array([s * Y[k, j, t] / 36500 * 7 * 1e4 + 2 * fee[VEN[k]] for k in i]); g = lambda b, c: np.array([s * ap(b, XF[k, j, t][None, c])[0] / 36500 * 7 * 1e4 + 2 * fee[VEN[k]] for k in i])
            W["rule"].append(real[np.argmin(g(bs, [0, 3]))]); W["rule+history"].append(real[np.argmin(g(bf, slice(None)))]); W["best possible"].append(real.min()); W["average venue"].append(real.mean()); W["today's cheapest"].append(real[np.argmin([s * XF[k, j, t, 0] / 36500 * 7 * 1e4 + 2 * fee[VEN[k]] for k in i])])
            for k in range(len(VEN)): W[VEN[k]].append(real[i.index(k)] if k in i else np.nan)
n = len(W["rule"]); r = np.array(W["rule"]); print("weekly decisions", n); T2 = {}
wk = np.repeat(np.arange(n), 1)
for k, v in W.items():
    v = np.array(v, float); d = v - r; d = d[~np.isnan(d)]; T2[k] = [round(float(np.nanmean(v)), 2), round(float(d.mean()), 2)]
    G = np.array(wkid)[~np.isnan(v - r)] if len(d) else []; rg = np.random.default_rng(1); u = np.unique(G); bm = [np.concatenate([d[G == g] for g in rg.choice(u, len(u))]).mean() for _ in range(400)] if len(u) else [0]; T2[k] += [round(float(q), 2) for q in np.quantile(bm, [.05, .95])]
    print(f"  {k:18} total cost for a week {np.nanmean(v):6.1f} bps (${np.nanmean(v):.2f} per $10k) | rule is cheaper by {d.mean():+5.1f} bps, 90% range {T2[k][2]:+.1f} to {T2[k][3]:+.1f}, ahead in {np.mean(d > 0):.0%}, level {np.mean(d == 0):.0%}")
json.dump(dict(venues=VEN, coins=len(coins), days=T, horizons=out, rule_test=dict(decisions=n, cost_bps_and_rule_saving=T2)), open(B / "justright/data/funding_model.json", "w"))
