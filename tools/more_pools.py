"""Step 2b of the registry: dollar-to-dollar pools, Curve, Fluid, stable-curve pools and Uniswap v4 pools with unusual fees. Same rule: the chain must confirm it."""
import json, sys, pathlib, itertools, time, threading, urllib.request, concurrent.futures as cf
from collections import Counter, defaultdict
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from discover import *
from verify import SV, S, Z
B = pathlib.Path(__file__).parents[1]
NEWSYM = {"DAI": "DAI", "PYUSD": "PYUSD", "FDUSD": "FDUSD", "USD1": "USD1", "GHO": "GHO", "crvUSD": "CRVUSD", "RLUSD": "RLUSD"}
D = {"USDC", "USDT", "USDS", "USDE", "DAI", "PYUSD", "FDUSD", "USD1", "GHO", "CRVUSD", "RLUSD", "EURC"}
FLUID, FLUID_CHAINS, NATIVE = "0x05Bd8269A20C472b148246De20E6852091BF16Ff", (1, 8453, 42161, 137, 9745, 56), "0x" + "ee" * 20
# Uniswap v4 (official deployments page): position manager remembers each pool's full key, quoter prices pools with hooks
V4 = {1: ("0xbd216513d74c8cf14cf4747e6aaa6420ff64ee9e", "0x99bd42b2b22e531f283b7f8a86dff631eb16a9d1"), 130: ("0x4529a01c7a0410167c5740c487a8de60232617bf", "0xf885781cb68a0be66aa2ac7eda5fe72bde7da907"), 10: ("0x3c3ea4b57a46241e54610e5f022e5c45859a1017", "0xd673f731edfe5aaf1bda7fd43d13bbb5150b87ca"),
      8453: ("0x7c5f5a4bbd8fd63184577525326123b519429bdc", "0xe1a6c5803e3c44368b171bd680c7d32dfc92ca47"), 42161: ("0xd88f38f930b7952f2db2432cb002e7abbf3dd869", "0x8928074ca1b241d8ec02815881c1af11e8bc5219"), 137: ("0x1ec2ebf4f37e7363fdfe3551602425af0b3ceef9", "0x31ab0dea31fc0ad5a54f03cd59c896ecd067447b"),
      480: ("0xc585e0f504613b5fbf874f21af14c65260fb41fa", "0xad02601f1be313c952ad198c0cbc3f87f9ee8e63"), 57073: ("0x1b35d13a2e2528f192637f14b05f0dc0e7deb566", "0x8928074ca1b241d8ec02815881c1af11e8bc5219"), 43114: ("0xb74b1f14d2754acfcbbe1a221023a5cf50ab8acd", "0xf27e532878b622d6b916f524e8711880107d4ef0"),
      56: ("0x7a4a5c919ae2541aed11041a1aeee68f1287f95b", "0x95c086d7fe28add842ee220fef225a777474d781"), 143: ("0x5b7ec4a94ff9bedb700fb82ab09d5846972f4016", "0xa222dd357a9076d1091ed6aa2e16c9742dd26891"), 999: ("0x0d7ab5b3db668128aff6f70c4ebc71d7d4da9bf9", "0x108bfe38532c98f8cd8d7ab49c9ddaa3675a1c5e")}
TRUST = {"uniswap", "sushiswap", "pancakeswap", "aerodrome", "aero", "kodiak", "prjx", "hyperswap", "ramses", "shadow-exchange", "agni", "etherex", "oku", "pharaoh", "hybra-finance", "quickswap", "traderjoe", "pangolin"}


def getj(u): return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": "Mozilla/5.0"}), timeout=25))


def main():
    reg = json.load(open(B / "justright/data/registry.json", encoding="utf-8")); name = {c["id"]: n for n, c in reg["chains"].items()}; T = {c["id"]: dict(reg["tokens"][n]) for n, c in reg["chains"].items()}
    for cid in T:                               # 1. more dollars
        cand = [t for t in li.get(str(cid), []) if t["symbol"] in NEWSYM and t.get("verificationStatus") == "verified" and t["address"].lower() not in T[cid]]
        for t, d in zip(cand, multi(cid, [(t["address"], sel("decimals()")) for t in cand]) if cand else []):
            if d and int(d, 16) == t["decimals"]: T[cid][t["address"].lower()] = [NEWSYM[t["symbol"]], t["symbol"], t["decimals"], 1 + ((CH[cid][1], t["address"].lower()) in cg)]
    fac, why = defaultdict(dict), Counter()
    for p in json.load(open(R / "pool2.json")):
        if p.get("factory") and p["dex"] in TRUST: fac[p["chain"]][p["factory"]] = (p["dex"], p["kind"], bool(p.get("solidly")))
    # v4 pools are known by id only: collect ids that hold dollars, plus the ones the first pass could not explain
    ids4, lock, last = defaultdict(dict), threading.Lock(), [0.0]
    for p in json.load(open(R / "pool1.json")):
        if len(p["pool"]) == 66: ids4[p["chain"]][p["pool"]] = p["liq"]
    def ds(j):
        c, a = j
        with lock:
            w = last[0] + 0.21 - time.time()
            if w > 0: time.sleep(w)
            last[0] = time.time()
        try: return c, getj(f"https://api.dexscreener.com/token-pairs/v1/{CH[c][0]}/{a}")
        except Exception: return c, []
    for c, ps in cf.ThreadPoolExecutor(6).map(ds, [(c, a) for c in V4 for a, x in T[c].items() if x[0] in ("USDC", "USDT", "USDS", "USDE", "PYUSD", "USD1") and int(a, 16)]):
        for p in ps:
            q = (p.get("liquidity") or {}).get("usd") or 0
            if len(p["pairAddress"]) == 66 and q > 20000: ids4[c][p["pairAddress"].lower()] = q
    names = ["slot0()", "tickSpacing()"]

    def chain(cid):
        res, t, w = [], T[cid], Counter(); st = [a for a, x in t.items() if x[0] in D and int(a, 16)]
        prs = [tuple(sorted(x, key=lambda q: int(q, 16))) for x in itertools.combinations(st, 2) if t[x[0]][0] != t[x[1]][0]]; q = []
        for f, (dex, kind, solid) in fac[cid].items():      # 2. ask every trusted factory for every dollar pair at every usual fee
            for a, b in prs:
                ab = word(a) + word(b)
                if kind == "v3": q += [(dex, "v3", a, b, f, S["getPool(address,address,uint24)"] + ab + word(x)) for x in (1, 5, 8, 10, 20, 50, 100, 200, 500, 3000)] + [(dex, "v3", a, b, f, S["getPool(address,address,int24)"] + ab + word(x)) for x in (1, 5, 10, 50, 60, 100)]
                elif solid: q += [(dex, "v2s", a, b, f, S["getPool(address,address,bool)"] + ab + word(1)), (dex, "v2v", a, b, f, S["getPool(address,address,bool)"] + ab + word(0))]
                else: q.append((dex, "v2", a, b, f, S["getPair(address,address)"] + ab))
        seen = {}
        for x, h in zip(q, multi(cid, [(x[4], x[5]) for x in q], 700) if q else []):
            if h and len(h) == 64 and int(h, 16): seen.setdefault(addr(int(h, 16)), x)
        ids = list(seen); d = multi(cid, [(i, S[n]) for i in ids for n in names]) if ids else []; bal = multi(cid, [(tok, sel("balanceOf(address)") + word(i)) for i in ids for tok in seen[i][2:4]]) if ids else []
        for k, i in enumerate(ids):
            dex, kind, a, b, f, _ = seen[i]; usd = sum(int(bal[2 * k + z] or "0", 16) / 10 ** t[seen[i][2 + z]][2] for z in (0, 1))
            if usd < 20000: w["dollar pool under $20k"] += 1; continue
            p = dict(chain=cid, id=i, dex=dex, t0=a, t1=b, liq=usd)
            if kind == "v3":
                if not (d[2 * k] and d[2 * k + 1]): continue
                p.update(kind="v3", ts=signed(int(d[2 * k + 1][:64], 16)))
            else: p.update(**({"v2s": dict(kind="solidly"), "v2v": dict(kind="v2", getfee=f)}.get(kind) or dict(kind="v2", fee=25 if dex == "pancakeswap" else 30)))
            res.append(p)
        if cid in FLUID_CHAINS:                 # 3. every Fluid pool with two known tokens
            v = words(post(CH[cid][2][0], "eth_call", [{"to": FLUID, "data": "0x" + sel("getAllPools()")}, "latest"]))
            for k in range(v[1]):
                i, a, b = (addr(z) for z in v[2 + 4 * k:5 + 4 * k]); a, b = (Z if x == NATIVE else x for x in (a, b))
                if a in t and b in t and t[a][0] != t[b][0]: res.append(dict(chain=cid, id=i, dex="fluid", kind="fluid", t0=a, t1=b, liq=0))
                else: w["fluid pool with an unknown token"] += 1
        if ids4.get(cid):                       # 4. Uniswap v4: get the full key, prove it hashes to the id
            L = list(ids4[cid])
            for i, h in zip(L, multi(cid, [(V4[cid][0], sel("poolKeys(bytes25)") + i[2:52] + "00" * 7) for i in L]) if cid in V4 else []):
                if not h or not int(h[256:320], 16) and not int(h[64:128], 16): w["v4 pool with no key on record"] += 1; continue
                if "0x" + keccak256(bytes.fromhex(h[:320])).hex() != i: w["v4 key does not match"] += 1; continue
                a, b, fee, ts, hook = addr(int(h[:64], 16)), addr(int(h[64:128], 16)), int(h[128:192], 16), signed(int(h[192:256], 16)), addr(int(h[256:320], 16))
                if a not in t or b not in t: w["v4 pool with an unknown token"] += 1; continue
                if t[a][0] == t[b][0]: continue
                p = dict(chain=cid, id=i, dex="uniswap", t0=a, t1=b, ts=ts, fee=fee, liq=ids4[cid][i])
                if int(hook, 16) == 0 and cid in SV: p.update(kind="v4", view=SV[cid])
                elif ids4[cid][i] >= 500000: p.update(kind="v4hook", quoter=V4[cid][1], hook=hook)
                else: w["v4 hook pool under $500k"] += 1; continue
                res.append(p)
        return cid, res, w
    out = []
    with cf.ThreadPoolExecutor(6) as ex:
        for cid, res, w in ex.map(chain, T): out += res; why += w
    ck, cur = {"ethereum": 1, "arbitrum": 42161, "base": 8453, "optimism": 10, "polygon": 137, "bsc": 56, "avalanche": 43114, "sonic": 146, "hyperliquid": 999, "monad": 143, "plasma": 9745}, []
    for p in getj("https://api.curve.finance/v1/getPools/big")["data"]["poolData"]:     # 5. Curve
        cid = ck.get(p.get("blockchainId"))
        if not cid or (p.get("usdTotal") or 0) < 100000: continue
        co = [Z if x["address"].lower() == NATIVE else x["address"].lower() for x in p["coins"]]
        cur += [(cid, p["address"].lower(), i, j, co[i], co[j], p["usdTotal"]) for i, j in itertools.combinations(range(len(co)), 2) if co[i] in T[cid] and co[j] in T[cid] and T[cid][co[i]][0] != T[cid][co[j]][0]]
    for cid in {x[0] for x in cur}:
        L = [x for x in cur if x[0] == cid]; a = lambda x: word(x[2]) + word(x[3]) + word(10 ** T[cid][x[4]][2])
        r = multi(cid, [(x[1], sel("get_dy(int128,int128,uint256)") + a(x)) for x in L] + [(x[1], sel("get_dy(uint256,uint256,uint256)") + a(x)) for x in L], 40)
        for k, x in enumerate(L):
            style = "int128" if r[k] else "uint256" if r[len(L) + k] else None
            if style: out.append(dict(chain=cid, id=x[1], dex="curve", kind="curve", t0=x[4], t1=x[5], i=x[2], j=x[3], style=style, liq=x[6]))
            else: why["curve pool that gives no quote"] += 1
    have = {(p["chain"], p["id"]) for p in reg["pools"] if p.get("step") != 3}
    out = [p for p in out if (name[p["chain"]], p["id"]) not in have]
    json.dump(dict(pools=out, tokens={str(c): v for c, v in T.items()}), open(R / "pool3.json", "w"), indent=0)
    print("new pools", len(out), Counter(p["kind"] for p in out)); print("dropped", dict(why))
    for p in sorted(out, key=lambda p: -p["liq"])[:26]: print(name[p["chain"]], p["dex"], p["kind"], T[p["chain"]][p["t0"]][1], T[p["chain"]][p["t1"]][1], round(p["liq"]), p.get("fee", ""), p.get("hook", "")[:10])
    print("fluid", [(name[p["chain"]], T[p["chain"]][p["t0"]][1] + "/" + T[p["chain"]][p["t1"]][1]) for p in out if p["kind"] == "fluid"])


if __name__ == "__main__": main()
