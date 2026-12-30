"""Compare my USDC->USDT answers with KyberSwap's live quotes. Reveals these sample trades to KyberSwap."""
import json, pathlib, sys, threading, time, urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.answers import Answers
from justright.market import Market
from justright import sources as src
a = Answers(Market("cache")); m = a.m; m.need("prices", "books", "pools")
stop = threading.Event(); threading.Thread(target=m._tick, args=(stop,), daemon=True).start()
def tok(n, c): return next((x, t[2]) for x, t in m.reg["tokens"][n].items() if t[0] == c and t[1] in ("USDC", "USDT", "USDT0"))
fair = None
for n in ("Ethereum", "Arbitrum", "BNB Chain", "Plasma", "Polygon"):
    for z in (10_000, 1_000_000, 10_000_000):
        if n in ("Plasma", "Polygon") and z > 10_000: continue
        w = a._swap_cost("USDC", "USDT", n, z); (u, du), (v, dv) = tok(n, "USDC"), tok(n, "USDT"); slug = src.KYBER.get(n, "plasma")
        try:
            d = json.load(urllib.request.urlopen(urllib.request.Request(f"https://aggregator-api.kyberswap.com/{slug}/api/v1/routes?tokenIn={u}&tokenOut={v}&amountIn={z * 10 ** du}", headers={"user-agent": "Mozilla/5.0"}), timeout=12))
            q = int(d["data"]["routeSummary"]["amountOut"]) / 10 ** dv; them = (z * m.price("USDC") / m.price("USDT") / q - 1) * 1e4
        except Exception as e: them = None; err = str(e)[:50]
        print(f"{n:10} ${z:>11,}  mine {w[0] if w else float('nan'):7.2f} bps   live quote " + (f"{them:7.2f} bps   difference {w[0] - them:+.2f}" if them is not None and w else err if them is None else f"{them:.2f}"), flush=True); time.sleep(1.3)
stop.set()
