"""Do clever mixes beat simple ones? 6 years, universe picked with only what was known then, dead coins included, costs charged."""
import json, numpy as np, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.portfolio import shrink, min_variance, hrp, inverse_vol, min_cvar
B = pathlib.Path(__file__).parents[1]; d = json.load(open(B / "research/hist/daily.json"))
OUT = set("USDC BUSD TUSD FDUSD USDP DAI UST USTC PAX EUR GBP AUD AEUR EURI USD1 XUSD USDE BFUSD PAXG XAUT WBTC WBETH BTCB BNSOL SUSD USDS USDSB VAI TRY BRL RUB UAH NGN IDRT BIDR BVND U RLUSD USDD".split())
S = [c for c in d if c not in OUT and not c.endswith(("UP", "DOWN"))]; t1 = max(v["k"][-1][0] for v in d.values()); t0 = t1 - 6 * 365 + 5; T = t1 - t0 + 1
P = np.full((T, len(S)), np.nan); V = np.zeros((T, len(S)))
for j, c in enumerate(S):
    for t, p, v in d[c]["k"]:
        if 0 <= t - t0 < T and p > 0: P[t - t0, j] = p; V[t - t0, j] = v
flat = [j for j in range(len(S)) if np.nanstd(np.diff(np.log(P[:, j][~np.isnan(P[:, j])]))) < .004]; V[:, flat] = 0; print("dropped as pegged:", [S[j] for j in flat])
R = np.zeros_like(P); R[1:] = np.where(np.isnan(P[1:]) | np.isnan(P[:-1]), 0, P[1:] / P[:-1] - 1); iB = S.index("BTC"); iE = S.index("ETH")
def run(N=20, look=120, every=30, fee=.003, cap=.25, slow=True):
    names = ["BTC only", "BTC+ETH", "equal split", "inverse risk", "HRP", "min variance"] + ["min CVaR"] * slow; W = {n: np.zeros(len(S)) for n in names}; X = {n: [] for n in names}; to = {n: 0 for n in names}; dead = 0; k = 0
    t1st = max(look, 90) + 1
    for t in range(t1st, T):
        if (t - t1st) % every == 0:
            k += 1; liq = V[t - 90:t].mean(0) * (~np.isnan(P[t - look - 1:t]).any(0)); u = np.argsort(-liq)[:N]; u = u[liq[u] > 0]; r = R[t - look:t][:, u]; c = shrink(r)
            dead += sum(d[S[j]]["status"] != "TRADING" for j in u)
            new = {"BTC only": [(iB, 1)], "BTC+ETH": [(iB, .5), (iE, .5)], "equal split": [(j, 1 / len(u)) for j in u], "inverse risk": zip(u, inverse_vol(c)), "HRP": zip(u, hrp(c)), "min variance": zip(u, min_variance(c, cap)), **({"min CVaR": zip(u, min_cvar(r, cap))} if slow else {})}
            cost = {}
            for n, w in new.items():
                z = np.zeros(len(S))
                for j, x in w: z[j] = x
                turn = np.abs(z - W[n]).sum(); to[n] += turn; cost[n] = turn * fee; W[n] = z
        else: cost = {}
        for n in names:
            g = W[n] @ R[t]; X[n].append(g - cost.get(n, 0)); W[n] = W[n] * (1 + R[t]) / (1 + g)
    return {n: np.array(x) for n, x in X.items()}, to, dead / k / N, len(X["BTC only"]) / 365
def quick(k): return run(**k, slow=False)


if __name__ == "__main__" and len(sys.argv) > 1:    # one variation at a time: python studies/mix.py '{"every": 7}' adds it to mix_variations.json
    kw, f = json.loads(sys.argv[1]), B / "studies/mix_variations.json"
    Y, *_ = quick(kw); old = json.load(open(f)) if f.exists() else {}
    old[str(kw)] = {m: round(float(Y[m].std() * 365 ** .5), 3) for m in ("BTC only", "equal split", "HRP", "min variance")}; json.dump(old, open(f, "w"), indent=1); print(kw, old[str(kw)])
elif __name__ == "__main__":
    X, to, dead, yrs = run(); print(f"{yrs:.1f} years, {dead:.0%} of picks later delisted")
    st = lambda x: (x.std() * 365 ** .5, np.exp(np.log1p(x).mean() * 365) - 1, (1 - np.cumprod(1 + x) / np.maximum.accumulate(np.cumprod(1 + x))).max(), -np.sort(x)[:max(1, len(x) // 100)].mean())
    res = {}
    for n, x in X.items():
        s = st(x); res[n] = [round(float(v), 4) for v in s]; print(f"{n:13} swings {s[0]:.0%}/yr  growth {s[1]:+.0%}/yr  worst fall {s[2]:.0%}  bad day (worst 1%) {s[3]:.1%}  traded {to[n] / yrs:.1f}x/yr")
    rng = np.random.default_rng(7); n = len(X["BTC only"]); blocks = lambda: np.concatenate([np.arange(s, s + 30) % n for s in rng.integers(0, n, n // 30)])
    cmpv = {}
    for a, b in (("min variance", "equal split"), ("min variance", "BTC only"), ("HRP", "equal split"), ("min CVaR", "min variance"), ("min variance", "BTC+ETH")):
        z = [(X[a][i].std() / X[b][i].std() - 1, np.log1p(X[a][i]).mean() * 365 - np.log1p(X[b][i]).mean() * 365) for i in (blocks() for _ in range(1000))]; z = np.array(z)
        cmpv[f"{a} vs {b}"] = [round(float(v), 3) for v in (*np.quantile(z[:, 0], [.05, .5, .95]), *np.quantile(z[:, 1], [.05, .5, .95]))]
        print(f"{a} vs {b}: risk {np.median(z[:, 0]):+.0%} (90% range {np.quantile(z[:, 0], .05):+.0%} to {np.quantile(z[:, 0], .95):+.0%}), growth difference {np.median(z[:, 1]):+.0%}/yr ({np.quantile(z[:, 1], .05):+.0%} to {np.quantile(z[:, 1], .95):+.0%})")
    out = B / "justright/data/mix_study.json"
    json.dump(dict(years=round(yrs, 1), later_delisted=round(dead, 3), table=res, columns=["swings_per_year", "growth_per_year", "worst_fall", "average_of_worst_1pct_days"], versus=cmpv, sensitivity=json.load(open(B / "studies/mix_variations.json"))), open(out, "w"))
