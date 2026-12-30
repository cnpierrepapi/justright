"""One wallet pulls QWAP's prices back to the outside market. This reads its public history and measures the rule it follows,
plus what each pool really earned per share (so new deposits are not mistaken for fees).
Read-only, about two minutes. Writes research/hist/qwap_keeper.json. Run after qwap_history.py: python studies/qwap_keeper.py"""
import calendar, collections, concurrent.futures as cf, json, pathlib, sys, time, urllib.parse, urllib.request
import numpy as np
ROOT = pathlib.Path(__file__).parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "studies")]
from justright.evm import MULTICALL3, decode_multicall, encode_multicall, sel
from qwap_history import klines, post

KEEPER, API = "0xd449ed9760b26ea66a8216a41932b0bf4ff02058", "https://testnet.qmsscan.io/api/v2/"
POOLS = {"WQMS/USDC": ("0x4b27678442acd1c273dba99e250efdc6feebdb10", 1e12), "USDT/WQMS": ("0x9e8529d158e1fccf8fb4187c1c732e7aaf01ae98", 1e-12), "WETH/WQMS": ("0xe9c81131e4165075aa6697869be558450b2f35e7", 1),
         "WBTC/WQMS": ("0x88e0b9c54aa4b8c7ef85e4bfcb0a1931ae70bd25", 1e-10), "WETH/WBTC": ("0x459e79fb4b44b97504942beeee08f947b721c5bd", 1e10)}


def pages(n):
    tx, nx = [], {}
    while len(tx) < n:
        for k in range(4):
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(API + f"addresses/{KEEPER}/transactions?" + urllib.parse.urlencode({"filter": "from", **nx}), headers={"user-agent": "Mozilla/5.0"}), timeout=20))
                break
            except Exception:
                time.sleep(2 ** k)
        else:
            break
        tx += [(x["block_number"], calendar.timegm(time.strptime(x["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))) for x in d["items"] if x["result"] == "success"]
        nx = d.get("next_page_params")
        if not nx:
            break
    return tx[:n]


def many(sig, b):
    r = post("eth_call", [{"to": MULTICALL3, "data": encode_multicall([(a, sel(sig)) for a, _ in POOLS.values()])}, hex(b)])
    return decode_multicall(r, len(POOLS)) if r else None


if __name__ == "__main__":
    tx = pages(700)
    bl = sorted({b for b, _ in tx} | {b - 1 for b, _ in tx})
    with cf.ThreadPoolExecutor(8) as ex:
        got = dict(zip(bl, ex.map(lambda b: many("getReserves()", b), bl)))
    price = lambda v: [int(h[64:128], 16) / int(h[:64], 16) * s for h, (_, s) in zip(v, POOLS.values())]
    a, z = min(t for _, t in tx) - 600, max(t for _, t in tx)
    with cf.ThreadPoolExecutor(2) as ex:
        E, B = ex.map(lambda s: klines(s, a // 300 * 300, z), ("ETHUSDT", "BTCUSDT"))
    G = collections.defaultdict(list)
    for b, t in tx:
        e, c = E.get(t // 300 * 300), B.get(t // 300 * 300)
        if not (got[b] and got[b - 1] and e and c):
            continue
        p, q, fair = price(got[b - 1]), price(got[b]), [0.5, 2, e / 0.5, c / 0.5, e / c]
        i = max(range(5), key=lambda i: abs(q[i] / p[i] - 1))       # the pool it traded in
        G[list(POOLS)[i]].append((p[i] / fair[i] - 1, q[i] / fair[i] - 1, t))
    out = {}
    for n, g in G.items():
        x, y, h = np.abs([v[0] for v in g]) * 100, np.abs([v[1] for v in g]) * 100, np.diff(sorted(v[2] for v in g)) / 3600
        out[n] = dict(resets=len(g), acts_at_pct=[round(float(np.quantile(x, k)), 2) for k in (0.05, 0.5, 0.95)], left_after_pct=round(float(np.median(y)), 2), hours_between=round(float(np.median(h)), 1))
    # what one share of each pool earned: sqrt(x*y) per share only grows by fees
    head = int(post("eth_blockNumber", []), 16)
    per = []
    for b in (head - 20 * 8640, head):
        s, r = many("totalSupply()", b), many("getReserves()", b)
        per.append([(int(k[:64], 16) * int(k[64:128], 16)) ** 0.5 / int(v, 16) for v, k in zip(s, r)])
    earn = {n: round((per[1][i] / per[0][i] - 1) * 365 / 20 * 100, 2) for i, n in enumerate(POOLS)}
    (ROOT / "research/hist/qwap_keeper.json").write_text(json.dumps(dict(summary=dict(wallet=KEEPER, from_day=min(t for _, t in tx), to_day=z, pools=out), fees_pct_year=earn)))
    print(json.dumps(out, indent=1), earn)
