"""Does the pool arithmetic match QWAP's own router? Balances and router answers are read in the same block. Live, read-only."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.evm import sel, word
from justright.market import QMS_RPC, QWAP_ROUTER, Market
from justright.pools import Chain, _w
from justright.qwap import along, paths
m = Market()
m.need("qwap")
q = m.g("qwap")
P = [p for p in q["pools"] if p["s0"] and p["s1"] and p["x"] * p["y"] > 0]
ch = Chain("QMS testnet", dict(rpc=[QMS_RPC], opstack=False), m.f)
jobs = []
for a, sizes in (("WQMS", (1, 200, 20000)), ("USDC", (1, 100, 10000)), ("USDT", (1, 100, 10000)), ("WETH", (0.001, 0.1, 5)), ("WBTC", (0.0001, 0.002, 0.2))):
    for b in ("WQMS", "USDC", "USDT", "WETH", "WBTC"):
        if a != b:
            for w in paths(P, a, b):
                ids = [x for i, f in w for x in ((P[i]["t0"], P[i]["t1"]) if f else (P[i]["t1"], P[i]["t0"]))]
                ids = ids[:1] + ids[1::2]
                da = q["dec"][P[w[0][0]]["id"]][0 if w[0][1] else 1]
                db = q["dec"][P[w[-1][0]]["id"]][1 if w[-1][1] else 0]
                for s in sizes:
                    jobs.append((w, s, da, db, sel("getAmountsOut(uint256,address[])") + word(int(s * 10 ** da)) + word(64) + word(len(ids)) + "".join(word(i) for i in ids)))
r = ch.multi([(p["id"], sel("getReserves()")) for p in P] + [(QWAP_ROUTER, j[4]) for j in jobs], 0, 2000)
raw = [[_w(h, 0), _w(h, 1)] for h in r[:len(P)]]
st = [[x / 10 ** d for x, d in zip(v, q["dec"][p["id"]])] for p, v in zip(P, raw)]
same = n = 0
worst = 0.0
for (w, s, da, db, _), h in zip(jobs, r[len(P):]):
    if not h:
        continue
    real, v = int(h[-64:], 16), int(s * 10 ** da)
    for i, first in w:                           # the contract's own whole-number sum
        x, y = raw[i] if first else raw[i][::-1]
        v = v * 997 * y // (x * 1000 + v * 997)
    n += 1
    same += v == real
    if s >= 100 and all(min(raw[i]) > 1e6 for i, _ in w):       # the everyday sum, where rounding to whole units can't matter
        worst = max(worst, abs(along(st, w, s) * 10 ** db / real - 1))
print(f"{n} router quotes: {same} match to the last unit. The decimal sums used in answers are within {worst * 1e4:.4f} bps on trades of 100 coins and up.")
sys.exit(same != n or n < 50 or worst > 5e-4)
