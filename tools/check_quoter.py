"""Check my pool math against Uniswap's own quote contract, live, both directions."""
import sys, json, time, statistics, concurrent.futures as cf, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.fetch import Fetcher
from justright.pools import *
from justright.evm import *
from justright.ladder import walk
R = json.load(open(pathlib.Path(__file__).parents[1] / "justright/data/registry.json", encoding="utf-8"))
Q = {"Ethereum": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", "Arbitrum": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", "Base": "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a", "Optimism": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", "Polygon": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e", "BNB Chain": "0x78D78E420Da98ad378D7799bE8f4AF69033EB077"}
from urllib.parse import urlsplit
f = Fetcher({urlsplit(u).hostname for c in R["chains"].values() for u in c["rpc"]})
sig = sel("quoteExactInputSingle((address,address,uint256,uint24,uint160))")
def one(n):
    ch = Chain(n, R["chains"][n], f); ch.block = hex(int(ch.rpc("eth_blockNumber", [], 0), 16) - 2); T = R["tokens"][n]
    ps = [p for p in R["pools"] if p["chain"] == n and p["dex"] == "uniswap" and p["kind"] == "v3"][:14]
    st, _ = read_chain(ch, ps); jobs = []
    for p in ps:
        if p["id"] not in st: continue
        s = st[p["id"]]
        for way in (0, 1):                      # sell token0, sell token1
            asset = T[p["t0"] if way == 0 else p["t1"]]; other = T[p["t1"] if way == 0 else p["t0"]]
            if asset[0] == other[0]: continue
            lad, o, mid = ladder(p, s, T, asset[0], "sell", {other[0]: 1.0})
            for want in (0.02, 0.3):            # share of the ladder we know
                cap = sum(d for _, d in lad); usd = cap * want
                if not usd: continue
                avg, filled, _ = walk(lad, usd); amt = usd / avg
                jobs.append((p, usd, amt, (Q[n], sig + word(p["t0"] if way == 0 else p["t1"]) + word(p["t1"] if way == 0 else p["t0"]) + word(int(amt * 10 ** asset[2])) + word(round(s["fee"] * 1e6)) + word(0)), other[2]))
    r = ch.multi([j[3] for j in jobs], 0, 12)
    return n, [(abs(int(h[:64], 16) / 10 ** j[4] / j[1] - 1) * 1e4, j[0]["id"][:8], round(j[2], 4)) for j, h in zip(jobs, r) if h], sum(h is None for h in r)
t = time.time()
for n, e, miss in cf.ThreadPoolExecutor(6).map(one, Q):
    v = sorted(x[0] for x in e)
    print(f"{n}: {len(v)} quotes, no answer {miss}, median difference {statistics.median(v):.4f} bps, 95% under {v[int(len(v) * .95)]:.3f}, worst {v[-1]:.2f} {max(e)[1:]}")
print(f"{time.time() - t:.0f}s")
