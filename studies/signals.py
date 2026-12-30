"""Which popular signals predict anything? Every one is scored on both halves of the history, with a bar raised for the number tried."""
import json, numpy as np, pathlib
B = pathlib.Path(__file__).parents[1]; d = json.load(open(B / "research/hist/daily.json")); C = json.load(open(B / "research/hist/ctx.json"))
OUT = set("USDC BUSD TUSD FDUSD USDP DAI UST USTC PAX EUR GBP AUD AEUR EURI USD1 XUSD USDE BFUSD PAXG XAUT WBTC WBETH BTCB BNSOL SUSD USDS USDSB VAI KGST RWUSD U RLUSD USDD TRY BRL".split())
S = [c for c in d if c not in OUT]; t1 = max(v["k"][-1][0] for v in d.values()); t0 = t1 - 6 * 365 + 5; T = t1 - t0 + 1
P = np.full((T, len(S)), np.nan); V = np.zeros((T, len(S)))
for j, c in enumerate(S):
    for t, p, v in d[c]["k"]:
        if 0 <= t - t0 < T and p > 0: P[t - t0, j] = p; V[t - t0, j] = v
L = np.log(P); R = np.vstack([np.zeros(len(S)), np.diff(L, axis=0)]); R0 = np.nan_to_num(R); iB = S.index("BTC")
rank = lambda x: np.argsort(np.argsort(x)) / (len(x) - 1) - .5
def nw(x, lag=0):
    x = np.asarray(x); n = len(x); u = x - x.mean(); s = u @ u / n + 2 * sum((1 - k / (lag + 1)) * (u[k:] @ u[:-k]) / n for k in range(1, lag + 1)); return x.mean() / (s / n) ** .5
SIG = {"up last week": lambda t, u: L[t, u] - L[t - 7, u], "up last 2 weeks": lambda t, u: L[t, u] - L[t - 14, u], "up last month": lambda t, u: L[t, u] - L[t - 30, u], "up last 3 months": lambda t, u: L[t, u] - L[t - 90, u],
       "up yesterday": lambda t, u: R0[t, u], "calm (low risk)": lambda t, u: -R0[t - 29:t + 1, u].std(0), "volume rising": lambda t, u: np.log(V[t - 6:t + 1, u].mean(0) / V[t - 29:t + 1, u].mean(0)), "bigger volume": lambda t, u: np.log(V[t - 29:t + 1, u].mean(0)),
       "near 3 month high": lambda t, u: L[t, u] - np.nanmax(L[t - 89:t + 1, u], 0), "no lottery spikes": lambda t, u: -R0[t - 29:t + 1, u].max(0), "thin (price moves per dollar)": lambda t, u: np.log((np.abs(R0[t - 29:t + 1, u]) / np.maximum(V[t - 29:t + 1, u], 1)).mean(0) + 1e-18)}
res = {k: [] for k in SIG}; ls = {k: [] for k in SIG}; prev = {}; when = []
for t in range(95, T - 8, 7):
    ok = ~np.isnan(P[t - 90:t + 1]).any(0); liq = V[t - 29:t + 1].mean(0) * ok; u = np.argsort(-liq)[:60]; u = u[liq[u] > 0]
    fut = np.array([(L[min(t + 7, T - 1), j] if not np.isnan(L[t + 7, j]) else L[:t + 8, j][~np.isnan(L[:t + 8, j])][-1]) - L[t, j] for j in u]); when.append(t)
    for k, f in SIG.items():
        x = f(t, u); res[k].append(np.corrcoef(rank(x), rank(fut))[0, 1]); o = np.argsort(x); q = len(u) // 5; w = dict([(j, 1 / q) for j in u[o[-q:]]] + [(j, -1 / q) for j in u[o[:q]]])
        turn = sum(abs(w.get(j, 0) - prev.get(k, {}).get(j, 0)) for j in set(w) | set(prev.get(k, {}))); prev[k] = w
        ls[k].append(sum(v * (np.exp(fut[list(u).index(j)]) - 1) for j, v in w.items()) - turn * .001)
h = len(when) // 2; print("weeks", len(when), "coins each week 60"); out = {}
print("COIN PICKING (rank link with next week; costs 0.1% per trade side)")
for k in SIG:
    a = np.array(res[k]); l = np.array(ls[k]); r = dict(link=a.mean(), t=nw(a), t1=nw(a[:h]), t2=nw(a[h:]), net_week=l.mean(), net_t=nw(l), net_t2=nw(l[h:])); out[k] = {x: round(float(y), 4) for x, y in r.items()}
    print(f"  {k:30} link {r['link']:+.3f} t {r['t']:+.1f} (halves {r['t1']:+.1f}, {r['t2']:+.1f}) | best fifth minus worst fifth after costs {r['net_week']:+.2%}/wk t {r['net_t']:+.1f}, second half {r['net_t2']:+.1f}")
print("MARKET TIMING for BTC next week"); M = {}
day = lambda k: {int(a): b for a, b in C[k].items()}
def ser(k): x = day(k); y = np.full(T, np.nan); last = np.nan
def ser(k):
    x = day(k); y = np.full(T, np.nan); last = np.nan
    for i in range(T): last = x.get(t0 + i, last); y[i] = last
    return np.roll(y, 1)                       # use yesterday's reading: today's may not have been published yet
s = {k: ser(k) for k in C}; lb = L[:, iB]; rv = np.array([R0[max(0, i - 29):i + 1, iB].std() * 365 ** .5 for i in range(T)])
lag = lambda x, k: np.concatenate([np.full(k, np.nan), x[k:] - x[:-k]])
TS = {"fear & greed": s["feargreed"], "fear & greed, weekly change": lag(s["feargreed"], 7), "stablecoin supply, monthly growth": lag(np.log(s["stables"]), 30), "stablecoin supply, weekly growth": lag(np.log(s["stables"]), 7), "BTC price vs holders' cost (MVRV)": s["btc:CapMVRVCur"], "active addresses, monthly change": lag(np.log(s["btc:AdrActCnt"]), 30),
      "coins leaving exchanges": np.convolve(np.nan_to_num(s["btc:FlowOutExUSD"] - s["btc:FlowInExUSD"]), np.ones(7), "full")[:T] / 1e9, "coins on exchanges, monthly change": lag(np.log(s["btc:SplyExNtv"]), 30), "hash rate, monthly change": lag(np.log(s["btc:HashRate"]), 30), "options fear (DVOL)": s["dvol:BTC"], "options fear minus real swings": s["dvol:BTC"] / 100 - rv,
      "stock fear (VIX)": s["vix"], "VIX, weekly change": lag(s["vix"], 7), "BTC up last month": lag(lb, 30), "BTC up last week": lag(lb, 7), "BTC above 100-day average": lb - np.array([lb[max(0, i - 99):i + 1].mean() for i in range(T)])}
for k, x in TS.items():
    i = np.arange(120, T - 8, 7); i = i[~np.isnan(x[i])]; y = lb[i + 7] - lb[i]; v = x[i]; m = len(i) // 2; z = lambda a, b: (rank(a) * rank(b)) * 12
    q = z(v, y); r = dict(link=q.mean(), t=nw(q, 4), t1=nw(z(v[:m], y[:m]), 4), t2=nw(z(v[m:], y[m:]), 4), weeks=len(i)); M[k] = {a: round(float(b), 4) for a, b in r.items()}
    print(f"  {k:36} link {r['link']:+.2f} t {r['t']:+.1f} (halves {r['t1']:+.1f}, {r['t2']:+.1f}) weeks {r['weeks']}")
n = len(SIG) + len(TS); print("signals tried", n, "-> bar for 'real' set at |t| > 3 with both halves agreeing")
real = lambda r: abs(r["t"]) > 3 and r["t1"] * r["t2"] > 0 and min(abs(r["t1"]), abs(r["t2"])) > 1.5
print("PASS picking:", [k for k, r in out.items() if real(r)], "| PASS and still pays after costs:", [k for k, r in out.items() if real(r) and abs(r["net_t"]) > 2 and r["net_t2"] > 1], "| PASS timing:", [k for k, r in M.items() if real(r)])
json.dump(dict(weeks=len(when), tried=n, picking=out, timing=M, passed_picking=[k for k, r in out.items() if real(r)], passed_timing=[k for k, r in M.items() if real(r)]), open(B / "justright/data/signal_study.json", "w"))
