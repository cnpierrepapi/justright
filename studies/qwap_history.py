"""Fetches what the QWAP study needs: every known pool's balances every 10 minutes since the QMS testnet began, and ETH and BTC outside prices.
Read-only, about two minutes. Writes research/hist/qwap.json. Run: python studies/qwap_history.py"""
import concurrent.futures as cf, json, pathlib, sys, time, urllib.request
ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
from justright.evm import MULTICALL3, decode_multicall, encode_multicall, sel
from justright.market import QMS_RPC, Market

STEP, OUT = 60, ROOT / "research" / "hist" / "qwap.json"


def post(method, params):
    b = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
    for k in range(4):
        try:
            d = json.load(urllib.request.urlopen(urllib.request.Request(QMS_RPC, b, {"content-type": "application/json", "user-agent": "Mozilla/5.0"}), timeout=20))
            if d.get("result") is not None:
                return d["result"]
        except Exception:
            pass
        time.sleep(0.5 * 2 ** k)
    return None


def klines(sym, a, b):
    out = {}
    while a < b:
        u = f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=5m&limit=1000&startTime={a * 1000}"
        r = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": "Mozilla/5.0"}), timeout=20))
        if not r:
            break
        out.update({int(x[0]) // 1000: float(x[1]) for x in r})
        a = int(r[-1][0]) // 1000 + 300
    return out


if __name__ == "__main__":
    m = Market()
    m.need("qwap")
    P = [p for p in m.g("qwap")["pools"] if p["s0"] and p["s1"] and p["x"] * p["y"] > 0]
    data = encode_multicall([(p["id"], sel("getReserves()")) for p in P] + [(MULTICALL3, sel("getCurrentBlockTimestamp()"))])
    head = int(post("eth_blockNumber", []), 16)

    def one(b):
        r = post("eth_call", [{"to": MULTICALL3, "data": data}, hex(b)])
        if not r:
            return None
        try:
            v = decode_multicall(r, len(P) + 1)
        except ValueError:
            return None                          # before Multicall3 existed on this chain
        return [int(v[-1], 16), [[int(h[:64], 16), int(h[64:128], 16)] if h else None for h in v[:-1]]]
    t = time.time()
    with cf.ThreadPoolExecutor(8) as ex:
        rows = [x for x in ex.map(one, range(head % STEP, head, STEP)) if x]
    print(len(rows), "moments read in", round(time.time() - t), "s, from", time.strftime("%d %b", time.gmtime(rows[0][0])), "to", time.strftime("%d %b", time.gmtime(rows[-1][0])))
    dec = {a: d for a, d in ((x["t0"], 0) for x in P)}
    out = {c: klines(s, rows[0][0] // 300 * 300, rows[-1][0]) for c, s in (("ETH", "ETHUSDT"), ("BTC", "BTCUSDT"))}
    x0 = rows[-1][1]
    scale = [[p["x"] / x0[i][0], p["y"] / x0[i][1]] for i, p in enumerate(P)]
    scale = [[10 ** round(__import__("math").log10(a)), 10 ** round(__import__("math").log10(b))] for a, b in scale]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dict(pools=[p["s0"] + "/" + p["s1"] for p in P], scale=scale, rows=rows, outside=out)))
    print("saved", OUT, OUT.stat().st_size // 1024, "KB")
