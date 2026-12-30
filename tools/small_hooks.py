"""Adds Uniswap v4 pools with a hook that hold $50,000 to $500,000 to the registry. Same rule as everywhere: the chain must confirm the pool's key,
its own quoter must price it both ways, and a $100 trade must cost under 0.1%: dearer pools are never the best way to do anything, and reading them costs time. Run with --write to save."""
import concurrent.futures as cf, json, pathlib, sys, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from discover import *
from more_pools import V4, getj
from justright.market import Market
from justright.pools import Chain, read_quoted
B = pathlib.Path(__file__).parents[1]
LOW = 50_000
reg = json.load(open(B / "justright/data/registry.json", encoding="utf-8"))
name = {c["id"]: n for n, c in reg["chains"].items()}
T = {c["id"]: reg["tokens"][n] for n, c in reg["chains"].items()}
have = {p["id"] for p in reg["pools"]}
ids, lock, last = {}, threading.Lock(), [0.0]


def look(j):
    c, a = j
    with lock:
        w = last[0] + 0.22 - time.time()
        if w > 0:
            time.sleep(w)
        last[0] = time.time()
    try:
        return c, getj(f"https://api.dexscreener.com/token-pairs/v1/{CH[c][0]}/{a}")
    except Exception:
        return c, []


# the coins that matter: dollars, ETH and BTC on every chain with Uniswap v4
jobs = [(c, a) for c in V4 if c in T for a, x in T[c].items() if x[0] in ("USDC", "USDT", "USDS", "USDE", "ETH", "BTC") and int(a, 16)]
t0 = time.time()
with cf.ThreadPoolExecutor(6) as ex:
    for c, ps in ex.map(look, jobs):
        for p in ps:
            q, i = (p.get("liquidity") or {}).get("usd") or 0, p["pairAddress"].lower()
            if len(i) == 66 and q >= LOW and i not in have:
                ids.setdefault(c, {})[i] = q
print(len(jobs), "coins looked up in", round(time.time() - t0), "s;", sum(map(len, ids.values())), "new v4 pools over", LOW)
found = []
for c, m in ids.items():
    L = list(m)
    for i, h in zip(L, multi(c, [(V4[c][0], sel("poolKeys(bytes25)") + i[2:52] + "00" * 7) for i in L])):
        if not h or "0x" + keccak256(bytes.fromhex(h[:320])).hex() != i:
            continue
        a, b, fee, ts, hook = addr(int(h[:64], 16)), addr(int(h[64:128], 16)), int(h[128:192], 16), signed(int(h[192:256], 16)), addr(int(h[256:320], 16))
        if a in T[c] and b in T[c] and T[c][a][0] != T[c][b][0] and int(hook, 16):
            found.append(dict(chain=name[c], id=i, dex="uniswap", t0=a, t1=b, ts=ts, fee=fee, kind="v4hook", quoter=V4[c][1], hook=hook, step=4, liq=m[i]))
m = Market()
m.need("prices", "safety")
good = []
for n in {p["chain"] for p in found}:
    ps = [p for p in found if p["chain"] == n]
    tok = reg["tokens"][n]
    usd = {t[0]: m.price(t[0]) for t in tok.values()}
    try:
        st = read_quoted(Chain(n, reg["chains"][n], m.f), ps, tok, usd)
    except Exception as e:
        print(n, "did not answer", e)
        continue
    for p in ps:
        s, u0, u1 = st.get((p["id"], p["t0"], p["t1"])), usd[tok[p["t0"]][0]], usd[tok[p["t1"]][0]]
        why = "no quote both ways"
        if s and s["0"] and s["1"]:
            (x, y), (v, w) = s["0"][0], s["1"][0]
            a, b = y * u1 / (x * u0) - 1, w * u0 / (v * u1) - 1
            most = max(x * u0 for x, _ in s["0"])
            why = None if abs(a) < 0.001 and abs(b) < 0.001 else f"$100 costs {-a:.2%} / {-b:.2%}"
            if not why:
                good.append(p)
        print(f"{n:10} {tok[p['t0']][0]}/{tok[p['t1']][0]:6} ${p['liq']:>10,.0f} hook {p['hook'][:10]}", "ADD" if not why else why, f"cost at $100 {-(a + b) / 2 * 1e4:.1f} bps, answers up to ${most:,.0f}" if not why else "")
print(len(good), "pass of", len(found), "with a hook")
if "--write" in sys.argv and good:
    reg["pools"] += [{k: v for k, v in p.items() if k != "liq"} for p in good]
    (B / "justright/data/registry.json").write_text(json.dumps(reg, separators=(",", ":")), encoding="utf-8")
    print("saved:", len(reg["pools"]), "pools")
