"""Compare my on-chain cost with a live quote service (KyberSwap) for the same trade. This check does reveal the sample trades to KyberSwap; the tool itself never does."""
import json, pathlib, statistics as st, sys, threading, time, urllib.request, concurrent.futures as cf
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.answers import Answers
from justright.market import Market
from justright.ladder import cost_bps
a = Answers(Market("cache")); m = a.m; m.need("prices", "books", "pools", "gas")
SL = {"Ethereum": "ethereum", "Base": "base", "Arbitrum": "arbitrum", "Optimism": "optimism", "BNB Chain": "bsc", "Polygon": "polygon", "Unichain": "unichain", "HyperEVM": "hyperevm", "Avalanche": "avalanche", "Monad": "monad"}
def token(n, c):
    want = {"BTC": ("cbBTC", "WBTC", "BTCB", "UBTC"), "ETH": ("WETH", "UETH"), "HYPE": ("WHYPE",), "BNB": ("WBNB",), "AVAX": ("WAVAX",), "POL": ("WPOL",), "MON": ("WMON",), "USDC": ("USDC",)}.get(c, (c,))
    T = m.reg["tokens"][n]
    for s in want:
        for ad, t in T.items():
            if t[1] == s and int(ad, 16): return ad, t[2]
CID = {"Ethereum": 1, "Base": 8453, "Arbitrum": 42161, "Optimism": 10, "BNB Chain": 56, "Polygon": 137, "Unichain": 130, "Avalanche": 43114}
gate, last = {"k": threading.Lock(), "p": threading.Lock()}, {"k": 0.0, "p": 0.0}
def go(w, u):
    with gate[w]:
        s = last[w] + 1.25 - time.time()
        if s > 0: time.sleep(s)
        last[w] = time.time()
    return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": "Mozilla/5.0"}), timeout=10))
def quote(j):
    n, c, usd, w = j; u, k = token(n, "USDC"), token(n, c)
    if not u or not k: return j, "no token"
    try:
        if w == "k": o = int(go(w, f"https://aggregator-api.kyberswap.com/{SL[n]}/api/v1/routes?tokenIn={u[0]}&tokenOut={k[0]}&amountIn={int(usd * 10 ** u[1])}")["data"]["routeSummary"]["amountOut"])
        else: o = int(go(w, f"https://api.paraswap.io/prices?srcToken={u[0]}&destToken={k[0]}&amount={int(usd * 10 ** u[1])}&srcDecimals={u[1]}&destDecimals={k[1]}&network={CID[n]}&side=SELL")["priceRoute"]["destAmount"])
        return j, (usd / (o / 10 ** k[1]), time.time() - 0.4)
    except Exception as e: return j, str(e)[:60]
J = [(n, c, u) for n, c in [("Ethereum", "ETH"), ("Base", "ETH"), ("Arbitrum", "ETH"), ("Optimism", "ETH"), ("Unichain", "ETH"), ("Base", "BTC"), ("Ethereum", "BTC"), ("Arbitrum", "BTC"), ("Ethereum", "LINK"), ("Ethereum", "UNI"), ("Ethereum", "AAVE"), ("Base", "AERO"), ("BNB Chain", "BNB"), ("HyperEVM", "HYPE"), ("Avalanche", "AVAX"), ("Polygon", "POL"), ("Ethereum", "PAXG"), ("Base", "VIRTUAL")] for u in (1000, 25000)]
J = [(*x, "p" if x[0] in CID and i % 4 < 2 else "k") for i, x in enumerate(J)]
stop = threading.Event(); th = threading.Thread(target=m._tick, args=(stop,), daemon=True); th.start(); time.sleep(1.5)
R = list(cf.ThreadPoolExecutor(8).map(quote, J)); time.sleep(1.5); stop.set(); th.join(8); D = []
for (n, c, u, _), q in R:
    k = a._chain_cost(c, n, "buy", u)
    if isinstance(q, tuple) and k:
        them = (q[0] / m.price_at(c, q[1]) - 1) * 1e4; D.append((u, k[0] - them)); print(f"{n:10} {c:8} ${u:>6}  mine {k[0]:7.1f} bps  quote {them:7.1f} bps  difference {k[0] - them:+6.1f}   {k[3]}")
    else: print(f"{n:10} {c:8} ${u:>6}  mine {k and round(k[0], 1)}  quote {q if not isinstance(q, tuple) else 'ok'}")
for u in (1000, 25000):
    v = [d for x, d in D if x == u]
    print(f"${u}: {len(v)} compared, middle difference {st.median(v):+.1f} bps, typical size {st.median(abs(z) for z in v):.1f}")
