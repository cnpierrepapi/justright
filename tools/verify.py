"""Step 2 of the registry: keep only pools the chain itself confirms: known tokens on both sides, right factory, no hooks."""
import json, sys, pathlib, concurrent.futures as cf
from collections import Counter, defaultdict
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from discover import *
SV = {1: "0x7ffe42c4a5deea5b0fec41c94c136cf115597227", 130: "0x86e8631a016f9068c3f085faf484ee3f5fdee8f2", 10: "0xc18a3169788f4f75a170290584eca6395c75ecdb", 8453: "0xa3c0c9b65bad0b08107aa264b0f3db444b867a71",
      42161: "0x76fd297e2d437cd7f76d50f01afe6160f86e9990", 137: "0x5ea1bd7974c8a611cbab0bdcafcb1d9cc9b3ba5a", 480: "0x51d394718bc09297262e368c1a481217fdeb71eb", 57073: "0x76fd297e2d437cd7f76d50f01afe6160f86e9990",
      43114: "0xc3c9e198c735a4b97e3e683f391ccbdd60b69286", 56: "0xd13dd3d6e93f276fafc9db9e6bb47c1180aee0c4", 143: "0x77395f3b2e73ae90843717371294fa97cc419d64", 999: "0x1656326235cb9e34cb58cade53ae30789ab32a1a"}
S = {k: sel(k) for k in ["slot0()", "liquidity()", "fee()", "tickSpacing()", "token0()", "token1()", "factory()", "getReserves()", "stable()", "globalState()", "getPool(address,address,uint24)", "getPool(address,address,int24)", "getPair(address,address)", "getPool(address,address,bool)", "getFee(address,bool)", "getSlot0(bytes32)", "getLiquidity(bytes32)"]}
Z = "0x" + "0" * 40
V4FEES = [(100, 1), (500, 10), (3000, 60), (10000, 200), (10, 1), (50, 1), (45, 1), (200, 4), (250, 5), (300, 6), (400, 8), (1000, 20), (2500, 50), (80, 1), (8, 1), (5, 1), (20, 1), (30, 1), (40, 1), (60, 1), (70, 1), (90, 1), (150, 3), (350, 7), (450, 9), (600, 12), (700, 14), (750, 15), (800, 16), (900, 18), (1500, 30), (2000, 40), (5000, 100), (500, 1), (100, 10), (3000, 10), (9900, 198), (450, 10), (99, 1), (75, 1), (25, 1), (15, 1), (12, 1), (120, 2), (100, 2), (55, 1), (35, 1), (65, 1), (85, 1), (95, 1), (1, 1), (2, 1), (3, 1), (4, 1), (6, 1), (7, 1), (9, 1)]


def main():
    toks = json.load(open(R / "tok1.json", encoding="utf-8")); P = json.load(open(R / "pool1.json"))
    T = {int(c): {t["address"]: t for t in v} for c, v in toks.items()}
    out, why = [], Counter()
    by = defaultdict(list)
    for p in P: by[p["chain"]].append(p)
    def chain(cid):
        res, w, t = [], Counter(), T[cid]
        L = [p for p in by[cid] if len(p["pool"]) == 42]
        names = ["slot0()", "fee()", "tickSpacing()", "token0()", "token1()", "factory()", "getReserves()", "stable()", "globalState()"]
        r = multi(cid, [(p["pool"], S[n]) for p in L for n in names]); k = len(names); second = []
        for i, p in enumerate(L):
            d = dict(zip(names, r[i * k:i * k + k]))
            if not (d["token0()"] and d["token1()"] and d["factory()"]): w["not a standard pool: " + p["dex"]] += 1; continue
            p["t0"], p["t1"], p["factory"] = (addr(int(d[x][:64], 16)) for x in ("token0()", "token1()", "factory()"))
            if p["t0"] not in t or p["t1"] not in t: w["unknown token on one side"] += 1; continue
            if d["slot0()"] and d["tickSpacing()"] and d["fee()"]:
                p.update(kind="v3", ts=signed(int(d["tickSpacing()"][:64], 16)), fee=int(d["fee()"][:64], 16))
                second += [(p, (p["factory"], S["getPool(address,address,uint24)"] + word(p["t0"]) + word(p["t1"]) + word(p["fee"]))), (p, (p["factory"], S["getPool(address,address,int24)"] + word(p["t0"]) + word(p["t1"]) + word(p["ts"])))]
            elif d["getReserves()"]:
                st = d["stable()"]
                if st and int(st[:64], 16): w["stable-curve pool, not handled"] += 1; continue
                p.update(kind="v2", solidly=st is not None)
                second += [(p, (p["factory"], S["getPair(address,address)"] + word(p["t0"]) + word(p["t1"]))), (p, (p["factory"], S["getPool(address,address,bool)"] + word(p["t0"]) + word(p["t1"]) + word(0))), (p, (p["factory"], S["getFee(address,bool)"] + word(p["pool"]) + word(0)))]
            elif d["globalState()"]: w["algebra pool, not handled: " + p["dex"]] += 1; continue
            else: w["other: " + p["dex"]] += 1; continue
        ans = multi(cid, [c for _, c in second]) if second else []
        for (p, (to, data)), a in zip(second, ans):
            if not a: continue
            v = int(a[:64], 16)
            if data[:8] == S["getFee(address,bool)"]:
                if v < 2000: p["getfee"] = v
            elif addr(v) == p["pool"]: p["ok"] = True
        for p in L:
            if "kind" not in p: continue
            if not p.pop("ok", None): w["factory does not list it: " + p["dex"]] += 1; continue
            res.append(p)
        # Uniswap v4: only pools whose id proves there is no hook contract
        V = [p for p in by[cid] if len(p["pool"]) == 66 and cid in SV]; good = []
        w["v4-style pool on a chain or dex not handled"] += sum(len(p["pool"]) == 66 and cid not in SV for p in by[cid])
        for p in V:
            a, b = p["base"], p["quote"]
            for x, y in {(a, b), (Z, b), (a, Z)}:
                x, y = sorted((x, y), key=lambda q: int(q, 16))
                for f, s in V4FEES:
                    if "0x" + keccak256(bytes.fromhex(word(x) + word(y) + word(f) + word(s) + word(0))).hex() == p["pool"]:
                        p.update(kind="v4", t0=x, t1=y, fee=f, ts=s, view=SV[cid])
            if "kind" not in p: w["v4 pool with a hook or odd fee"] += 1; continue
            good.append(p)
        r = multi(cid, [(p["view"], S["getSlot0(bytes32)"] + p["pool"][2:]) for p in good]) if good else []
        for p, a in zip(good, r):
            if a and int(a[:64], 16) and all(x in t or x == Z for x in (p["t0"], p["t1"])): res.append(p)
            else: w["v4 unknown token"] += 1
        return cid, res, w
    fac = Counter()
    for cid, res, w in cf.ThreadPoolExecutor(6).map(chain, by):
        why += w; out += res
        for p in res: fac[(CH[cid][0], p["dex"], p["kind"], p.get("factory", "")[:12], str(p.get("getfee", "")))] += 1
    json.dump(out, open(R / "pool2.json", "w"), indent=0)
    print("kept", len(out), Counter(p["kind"] for p in out), "liquidity $%.0fm of $%.0fm" % (sum(p["liq"] for p in out) / 1e6, sum(p["liq"] for p in P) / 1e6))
    print("dropped", why.most_common(40)); 
    for k, v in sorted(fac.items()): print(v, *k)


if __name__ == "__main__": main()
