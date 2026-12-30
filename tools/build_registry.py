"""Step 3: write the shipped registry (tokens, pools, chains) from the checked lists."""
import json, pathlib, time
from collections import Counter
B = pathlib.Path(__file__).parents[1]; R = B / "research"
V2FEE = {"uniswap": 30, "sushiswap": 30, "pancakeswap": 25, "quickswap": 30, "pangolin": 30, "traderjoe": 30}
GOLD = {"PAXG": "PAXG", "XAUt": "XAUT", "XAUt0": "XAUT"}
KEEP = {"uniswap", "sushiswap", "pancakeswap", "quickswap", "pangolin", "traderjoe", "aerodrome", "aero", "velodrome", "kodiak", "prjx", "hyperswap", "ramses", "shadow-exchange", "agni", "etherex", "oku", "pharaoh", "hybra-finance"}
CH = {
 "Ethereum": (1, "ETH", "Ethereum", "ethereum", ["https://ethereum-rpc.publicnode.com", "https://eth.drpc.org"], 0),
 "Base": (8453, "ETH", "Base", "base", ["https://base-rpc.publicnode.com", "https://mainnet.base.org", "https://base.drpc.org"], 1),
 "Arbitrum": (42161, "ETH", "Arbitrum", "arbitrum", ["https://arbitrum-one-rpc.publicnode.com", "https://arb1.arbitrum.io/rpc", "https://arbitrum.drpc.org"], 0),
 "Optimism": (10, "ETH", "OP Mainnet", "optimism", ["https://optimism-rpc.publicnode.com", "https://mainnet.optimism.io", "https://optimism.drpc.org"], 1),
 "Unichain": (130, "ETH", "Unichain", "unichain", ["https://unichain-rpc.publicnode.com", "https://mainnet.unichain.org", "https://unichain.drpc.org"], 1),
 "Ink": (57073, "ETH", "Ink", "ink", ["https://rpc-gel.inkonchain.com", "https://rpc-qnd.inkonchain.com", "https://ink.drpc.org"], 1),
 "Polygon": (137, "POL", "Polygon", "polygon_pos", ["https://polygon-bor-rpc.publicnode.com", "https://polygon.drpc.org"], 0),
 "BNB Chain": (56, "BNB", "BSC", "", ["https://bsc-rpc.publicnode.com", "https://bsc-dataseed.bnbchain.org", "https://bsc-dataseed1.defibit.io"], 0),
 "Avalanche": (43114, "AVAX", "Avalanche", "", ["https://avalanche-c-chain-rpc.publicnode.com", "https://api.avax.network/ext/bc/C/rpc"], 0),
 "HyperEVM": (999, "HYPE", "Hyperliquid L1", "", ["https://rpc.hyperliquid.xyz/evm", "https://hyperliquid.drpc.org"], 0),
 "Monad": (143, "MON", "Monad", "", ["https://rpc.monad.xyz", "https://monad.drpc.org"], 0),
 "World Chain": (480, "ETH", "World Chain", "worldchain", ["https://worldchain-mainnet.g.alchemy.com/public", "https://worldchain.drpc.org"], 1),
 "Linea": (59144, "ETH", "Linea", "linea", ["https://linea-rpc.publicnode.com", "https://rpc.linea.build"], 0),
 "Sonic": (146, "S", "Sonic", "", ["https://sonic-rpc.publicnode.com", "https://rpc.soniclabs.com"], 0),
 "Plasma": (9745, "XPL", "Plasma", "", ["https://rpc.plasma.to"], 0),
 "Berachain": (80094, "BERA", "Berachain", "", ["https://berachain-rpc.publicnode.com", "https://rpc.berachain.com"], 0),
 "Mantle": (5000, "MNT", "Mantle", "mantle", ["https://mantle-rpc.publicnode.com", "https://rpc.mantle.xyz"], 0),
}
# QMS testnet: the five tokens that sit in four or more QWAP pools each, names read from the chain on 29 Dec 2026
QMS = {"0x9aa510295ac664a3d5a3182a3efe959de2b12c34": "WQMS", "0xdd4d61df875cc613e1372c78827a5f4c2741bf11": "USDC", "0x5d1386fc130143f92511bc2d18124d3e414ed429": "USDT", "0x43d7c8434a5290a32c8725224870ad6f85132a31": "WETH", "0x5ebfe302200a5b22e182a5c0d10444fe44b2a678": "WBTC"}
toks = json.load(open(R / "tok1.json", encoding="utf-8")); pools = json.load(open(R / "pool2.json"))
name = {v[0]: k for k, v in CH.items()}; Z = "0x" + "0" * 40
T = {name[int(c)]: {t["address"]: [GOLD.get(t["symbol"], t["asset"]), t["symbol"], t["decimals"], t["lists"]] for t in v} for c, v in toks.items()}
for k, v in CH.items(): T[k][Z] = [v[1], v[1], 18, 2]
QUOTE = ["USDC", "USDT", "USDS", "USDE", "EURC"]
P, drop = [], Counter()
for p in sorted(pools, key=lambda x: -x["liq"]):
    c = name[p["chain"]]; t = T[c]
    if p["dex"] not in KEEP: drop["dex not on the known list"] += 1; continue
    a0, a1 = t[p["t0"]][0], t[p["t1"]][0]
    if a0 == a1 or (a0 in QUOTE and a1 in QUOTE): drop["same thing on both sides"] += 1; continue
    r = dict(chain=c, id=p["pool"], dex=p["dex"], kind=p["kind"], t0=p["t0"], t1=p["t1"])
    if p["kind"] == "v2":
        if p.get("solidly"): r["getfee"] = p["factory"]
        elif p["dex"] in V2FEE: r["fee"] = V2FEE[p["dex"]]
        else: drop["fee unknown"] += 1; continue
    else:
        r["ts"] = p["ts"]
        if p["kind"] == "v4": r.update(view=p["view"], fee=p["fee"])
    P.append(r)
X = json.load(open(R / "pool3.json"))         # dollars, Curve, Fluid, v4 (more_pools.py)
for c, t in X["tokens"].items(): T[name[int(c)]].update(t)
seen = {(p["chain"], p["id"], p["t0"], p["t1"]) for p in P}
for p in sorted(X["pools"], key=lambda x: -x["liq"]):
    r = {k: v for k, v in p.items() if k != "liq"} | dict(chain=name[p["chain"]], step=3)
    if (r["chain"], r["id"], r["t0"], r["t1"]) not in seen: P.append(r)
json.dump(dict(built=time.strftime("%Y-%m-%d"), chains={k: dict(id=v[0], native=v[1], llama=v[2], growthepie=v[3], rpc=v[4], opstack=bool(v[5])) for k, v in CH.items()}, tokens=T, pools=P, qms=QMS), open(B / "justright/data/registry.json", "w"), separators=(",", ":"))
print("pools", len(P), "dropped", dict(drop), "KB", (B / "justright/data/registry.json").stat().st_size // 1024)
A = Counter()
for p in P: A[p["chain"], T[p["chain"]][p["t0"]][0] if T[p["chain"]][p["t0"]][0] not in QUOTE else T[p["chain"]][p["t1"]][0]] += 1
d = {}
for (c, a), n in A.items(): d.setdefault(a, []).append(f"{c}:{n}")
for a, l in sorted(d.items(), key=lambda x: -len(x[1])): print(a, len(l), " ".join(l))
