"""Step 1 of the registry: pick token addresses (two lists must agree or one list plus the chain itself), then ask which pools hold them."""
import json, sys, time, urllib.request, concurrent.futures as cf, threading, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.evm import *
R = pathlib.Path(__file__).parents[1] / "research"
CH = {1: ("ethereum", "ethereum", ["https://ethereum-rpc.publicnode.com"]), 8453: ("base", "base", ["https://base-rpc.publicnode.com", "https://mainnet.base.org"]),
      42161: ("arbitrum", "arbitrum-one", ["https://arbitrum-one-rpc.publicnode.com", "https://arb1.arbitrum.io/rpc"]), 10: ("optimism", "optimistic-ethereum", ["https://optimism-rpc.publicnode.com"]),
      130: ("unichain", "unichain", ["https://unichain-rpc.publicnode.com"]), 57073: ("ink", "ink", ["https://rpc-gel.inkonchain.com"]), 137: ("polygon", "polygon-pos", ["https://polygon-bor-rpc.publicnode.com"]),
      56: ("bsc", "binance-smart-chain", ["https://bsc-rpc.publicnode.com"]), 43114: ("avalanche", "avalanche", ["https://avalanche-c-chain-rpc.publicnode.com"]), 999: ("hyperevm", "hyperevm", ["https://rpc.hyperliquid.xyz/evm"]),
      143: ("monad", "monad", ["https://rpc.monad.xyz"]), 480: ("worldchain", "world-chain", ["https://worldchain-mainnet.g.alchemy.com/public"]), 59144: ("linea", "linea", ["https://linea-rpc.publicnode.com"]),
      146: ("sonic", "sonic", ["https://sonic-rpc.publicnode.com"]), 9745: ("plasma", "plasma", ["https://rpc.plasma.to"]), 80094: ("berachain", "berachain", ["https://berachain-rpc.publicnode.com"]), 5000: ("mantle", "mantle", ["https://mantle-rpc.publicnode.com"])}
SYM = {"WBTC": "BTC", "cbBTC": "BTC", "BTCB": "BTC", "kBTC": "BTC", "UBTC": "BTC", "WETH": "ETH", "ETH": "ETH", "UETH": "ETH", "wstETH": "WSTETH", "weETH": "WEETH", "SOL": "SOL", "XRP": "XRP", "cbXRP": "XRP", "DOGE": "DOGE", "cbDOGE": "DOGE",
       "WBNB": "BNB", "WPOL": "POL", "WAVAX": "AVAX", "WHYPE": "HYPE", "WMON": "MON", "WBERA": "BERA", "WMNT": "MNT", "WXPL": "XPL", "LINK": "LINK", "UNI": "UNI", "AAVE": "AAVE", "ARB": "ARB", "OP": "OP", "ENA": "ENA", "ONDO": "ONDO", "CRV": "CRV",
       "PENDLE": "PENDLE", "LDO": "LDO", "MORPHO": "MORPHO", "AERO": "AERO", "PEPE": "PEPE", "SHIB": "SHIB", "SKY": "SKY", "VIRTUAL": "VIRTUAL", "ZORA": "ZORA", "WLD": "WLD", "ETHFI": "ETHFI", "PAXG": "PAXG", "XAUt": "XAUT", "XAUt0": "XAUT",
       "TSLAx": "TSLA", "NVDAx": "NVDA", "SPYx": "SPY", "USDC": "USDC", "USDT": "USDT", "USDT0": "USDT", "USD₮0": "USDT", "USDS": "USDS", "USDe": "USDE", "EURC": "EURC", "INJ": "INJ", "FET": "FET", "GRT": "GRT", "ADA": "ADA", "LTC": "LTC", "wS": "S"}
li = json.load(open(R / "lifi_tokens.json", encoding="utf-8"))["tokens"]
cg = {}
for x in json.load(open(R / "cg_list.json", encoding="utf-8")):
    for p, a in (x["platforms"] or {}).items():
        if a: cg[(p, a.lower())] = x["id"]


def post(u, m, p):
    r = urllib.request.Request(u, json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode(), {"content-type": "application/json", "user-agent": "Mozilla/5.0"})
    d = json.load(urllib.request.urlopen(r, timeout=15))
    if "error" in d: raise Exception(str(d["error"])[:120])
    return d["result"]


def multi(cid, calls, size=300):
    out = []
    for i in range(0, len(calls), size):
        part = calls[i:i + size]
        for k in range(4):
            u = CH[cid][2][k % len(CH[cid][2])]
            try:
                out += decode_multicall(post(u, "eth_call", [{"to": MULTICALL3, "data": encode_multicall(part)}, "latest"]), len(part)); break
            except Exception as e:
                err = e; time.sleep(0.5 * (k + 1))
        else: raise err
    return out


def text(h):
    if not h: return None
    b = bytes.fromhex(h)
    try: return (b[64:64 + int.from_bytes(b[32:64], "big")] if len(b) >= 96 else b.rstrip(b"\0")).decode()
    except Exception: return None


def main():
    toks = {}
    for cid, (slug, plat, _) in CH.items():
        cand = []
        for t in li.get(str(cid), []):
            a = t["address"].lower()
            if t["symbol"] in SYM and t.get("verificationStatus") != "flagged" and int(a, 16) and not (t["symbol"] == "SOL" and t["decimals"] not in (9, 18)):
                if t.get("verificationStatus") == "verified" or (plat, a) in cg: cand.append(t)
        r = multi(cid, [(t["address"], sel("decimals()")) for t in cand] + [(t["address"], sel("symbol()")) for t in cand])
        n = len(cand)
        for i, t in enumerate(cand):
            d = int(r[i], 16) if r[i] else None
            if d != t["decimals"]: print("skip decimals", slug, t["symbol"], t["address"], d); continue
            toks.setdefault(str(cid), []).append(dict(asset=SYM[t["symbol"]], symbol=t["symbol"].replace("USD₮0", "USDT0"), address=t["address"].lower(), decimals=d, onchain=(text(r[n + i]) or "?")[:16], lists=1 + ((plat, t["address"].lower()) in cg)))
    json.dump(toks, open(R / "tok1.json", "w"), indent=0)
    print({CH[int(c)][0]: len(v) for c, v in toks.items()})
    STB = {"USDC", "USDT", "USDS", "USDE", "EURC"}
    jobs = [(c, t) for c, v in toks.items() for t in v if t["asset"] not in STB] ; print("lookups", len(jobs))
    gate, last = threading.Lock(), [0.0]
    def one(j):
        c, t = j
        for k in range(3):
            with gate:
                w = last[0] + 0.21 - time.time()
                if w > 0: time.sleep(w)
                last[0] = time.time()
            try:
                return c, t, json.load(urllib.request.urlopen(urllib.request.Request(f"https://api.dexscreener.com/token-pairs/v1/{CH[int(c)][0]}/{t['address']}", headers={"user-agent": "Mozilla/5.0"}), timeout=12))
            except Exception as e: err = e; time.sleep(1.5)
        return c, t, []
    P = {}
    for c, t, ps in cf.ThreadPoolExecutor(8).map(one, jobs):
        for p in ps:
            q = (p.get("liquidity") or {}).get("usd") or 0
            if q >= 50000: P[(c, p["pairAddress"].lower())] = dict(chain=int(c), pool=p["pairAddress"].lower(), dex=p["dexId"], labels=p.get("labels") or [], base=p["baseToken"]["address"].lower(), quote=p["quoteToken"]["address"].lower(), liq=q, vol=(p.get("volume") or {}).get("h24") or 0)
    json.dump(list(P.values()), open(R / "pool1.json", "w"))
    from collections import Counter
    print("pools over $50k", len(P)); print(Counter((p["dex"], ",".join(p["labels"])) for p in P.values()).most_common(60))


if __name__ == "__main__": main()
