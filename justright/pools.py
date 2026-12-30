"""Reads real pool state from the chains and turns it into ladders. Always reads the whole shipped list of pools,
so the servers that answer never learn which coin or size was asked about."""
import json, math, time, concurrent.futures as cf
from .evm import MULTICALL3, addr, decode_multicall, encode_multicall, sel, signed, word
from .ladder import v2_ladder, v3_ladder

S = {k: sel(k) for k in ("slot0()", "liquidity()", "fee()", "tickBitmap(int16)", "ticks(int24)", "getReserves()", "getFee(address,bool)",
                         "getSlot0(bytes32)", "getLiquidity(bytes32)", "getTickBitmap(bytes32,int16)", "getTickLiquidity(bytes32,int24)",
                         "getCurrentBlockTimestamp()", "getBlockNumber()", "getL1Fee(bytes)")}
Q96 = 2 ** 96
REACH = 0.05            # how far from the current price we read, as a fraction
MAIN = {"USDC", "USDT"}                           # the dollars people actually hold
STABLE = MAIN | {"USDS", "USDE", "DAI", "PYUSD", "FDUSD", "USD1", "GHO", "CRVUSD", "RLUSD"}
FLUID = "0x05Bd8269A20C472b148246De20E6852091BF16Ff"
# Some pools can only be priced by asking their own contract. We always ask for this same list of sizes, so yours stays here.
SIZES = [100, 1e3, 1e4, 3e4, 1e5, 3e5, 1e6, 2e6, 4e6, 7e6, 1e7, 2e7, 5e7]
QUOTED = {"curve", "fluid", "solidly", "v4hook"}


def quote_call(p, zero_to_one, amount):
    if p["kind"] == "curve":
        i, j = (p["i"], p["j"]) if zero_to_one else (p["j"], p["i"])
        return p["id"], sel(f"get_dy({p['style']},{p['style']},uint256)") + word(i) + word(j) + word(amount)
    if p["kind"] == "fluid":
        return FLUID, sel("estimateSwapIn(address,bool,uint256,uint256)") + word(p["id"]) + word(int(zero_to_one)) + word(amount) + word(0)
    if p["kind"] == "solidly":
        return p["id"], sel("getAmountOut(uint256,address)") + word(amount) + word(p["t0"] if zero_to_one else p["t1"])
    key = word(p["t0"]) + word(p["t1"]) + word(p["fee"]) + word(p["ts"]) + word(p["hook"])
    return p["quoter"], sel("quoteExactInputSingle(((address,address,uint24,int24,address),bool,uint128,bytes))") + word(32) + key + word(int(zero_to_one)) + word(amount) + word(256) + word(0)


def read_quoted(chain, pools, tokens, usd, ttl=45):
    """-> {(pool id, token0, token1): {'0': [(paid, received)...], '1': [...]}} in whole coins, for each direction."""
    calls, tag = [], []
    for p in pools:
        for d in (0, 1):
            a, _, dec, _ = tokens[p["t0"] if d == 0 else p["t1"]]
            if not usd.get(a) or not usd.get(tokens[p["t1"] if d == 0 else p["t0"]][0]):
                continue
            for s in SIZES:
                n = float(f"{s / usd[a]:.3g}")          # rounded, so the same amounts are asked for all day
                calls.append(quote_call(p, d == 0, int(n * 10 ** dec)))
                tag.append(((p["id"], p["t0"], p["t1"]), str(d), n, tokens[p["t1"] if d == 0 else p["t0"]][2]))
    out = {}
    if not calls:
        return out
    for (k, d, n, dec), h in zip(tag, chain.multi(calls, ttl, 90)):
        got = _w(h, 0)
        row = out.setdefault(k, {"kind": "quoted", "0": [], "1": []})[d]
        full = len(row) and row[-1] is None
        row.append((n, got / 10 ** dec) if got and not full else None)     # first refusal ends the list: it can't take more
    for v in out.values():
        for d in "01":
            v[d] = [x for x in v[d] if x]
    return out


class Chain:
    """One chain: tries each public connection in turn, checks the answer, remembers which one works."""

    def __init__(self, name, info, fetcher, block="latest"):
        self.name, self.info, self.f, self.first, self.block = name, info, fetcher, 0, block

    def rpc(self, method, params, ttl=20, timeout=10):
        n, err = len(self.info["rpc"]), None
        for k in range(n):
            i = (self.first + k) % n
            a = self.f.get(self.info["rpc"][i], {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ttl=ttl, timeout=timeout, tries=1, max_stale=ttl,
                           check=lambda d: isinstance(d, dict) and d.get("result") is not None)
            if a.ok:
                self.first = i
                return a.data["result"]
            err = a.error
        raise ConnectionError(f"{self.name}: {err}")

    def multi(self, calls, ttl=20, size=900):
        parts = [calls[i:i + size] for i in range(0, len(calls), size)]

        def go(p):
            for half in (p, None):
                try:
                    if half is not None:
                        return decode_multicall(self.rpc("eth_call", [{"to": MULTICALL3, "data": encode_multicall(p)}, self.block], ttl), len(p))
                    m = len(p) // 2              # too heavy for this server: halve it once
                    return sum((decode_multicall(self.rpc("eth_call", [{"to": MULTICALL3, "data": encode_multicall(q)}, self.block], ttl), len(q)) for q in (p[:m], p[m:]) if q), [])
                except (ConnectionError, ValueError) as e:
                    err = e
            raise err
        if len(parts) == 1:
            return go(parts[0])
        with cf.ThreadPoolExecutor(4) as ex:
            return [x for r in ex.map(go, parts) for x in r]


def _w(h, i, bits=256, sign=False):
    if h is None or len(h) < 64 * (i + 1):
        return None
    v = int(h[64 * i:64 * i + 64], 16)
    return signed(v, 256) if sign else v


def read_chain(chain, pools, ttl=60, tick_ttl=900):
    """-> ({pool id: state}, chain facts). Pools that do not answer are simply missing."""
    calls, where = [(MULTICALL3, S["getCurrentBlockTimestamp()"]), (MULTICALL3, S["getBlockNumber()"])], []
    for p in pools:
        a = len(calls)
        if p["kind"] == "v2":
            calls.append((p["id"], S["getReserves()"]))
            if "getfee" in p:
                calls.append((p["getfee"], S["getFee(address,bool)"] + word(p["id"]) + word(0)))
        elif p["kind"] == "v3":
            calls += [(p["id"], S["slot0()"]), (p["id"], S["liquidity()"]), (p["id"], S["fee()"])]
        else:
            calls += [(p["view"], S["getSlot0(bytes32)"] + p["id"][2:]), (p["view"], S["getLiquidity(bytes32)"] + p["id"][2:])]
        where.append(a)
    r = chain.multi(calls, ttl)
    facts = dict(block_time=_w(r[0], 0), block=_w(r[1], 0), read_at=time.time())
    st, c2, w2 = {}, [], []
    for p, a in zip(pools, where):
        if p["kind"] == "v2":
            x, y = _w(r[a], 0), _w(r[a], 1)
            fee = _w(r[a + 1], 0) if "getfee" in p else p["fee"]
            if x and y and fee is not None and fee < 1000:
                st[p["id"]] = dict(kind="v2", r0=x, r1=y, fee=fee / 1e4)
            continue
        sq, tick, L = _w(r[a], 0), _w(r[a], 1, sign=True), _w(r[a + 1], 0)
        if p["kind"] == "v3":
            fee = _w(r[a + 2], 0)
        else:
            proto, lp = _w(r[a], 2), _w(r[a], 3)
            fee = None if lp is None else lp + max((proto or 0) & 0xFFF, (proto or 0) >> 12)
        if not sq or L is None or fee is None or fee >= 200000 or tick is None or abs(tick) > 887272:
            continue
        ts = p["ts"]
        span = math.log(1 + REACH) / math.log(1.0001)
        lo, hi = (math.floor((tick - span) / ts) >> 8), (math.floor((tick + span) / ts) >> 8)
        st[p["id"]] = dict(kind=p["kind"], sqrt=sq / Q96, tick=tick, L=L, fee=fee / 1e6, ticks={}, lo=lo * 256 * ts, hi=(hi + 1) * 256 * ts)
        for wd in range(lo, hi + 1):
            c2.append((p["id"], S["tickBitmap(int16)"] + word(wd)) if p["kind"] == "v3" else (p["view"], S["getTickBitmap(bytes32,int16)"] + p["id"][2:] + word(wd)))
            w2.append((p, wd))
    c3, w3 = [], []
    if c2:
        for (p, wd), h in zip(w2, chain.multi(c2, tick_ttl)):
            m = _w(h, 0)
            if m is None:
                st.pop(p["id"], None)
                continue
            while m:
                bit = m & -m
                t = ((wd << 8) + bit.bit_length() - 1) * p["ts"]
                m ^= bit
                c3.append((p["id"], S["ticks(int24)"] + word(t)) if p["kind"] == "v3" else (p["view"], S["getTickLiquidity(bytes32,int24)"] + p["id"][2:] + word(t)))
                w3.append((p["id"], t))
    if c3:
        for (pid, t), h in zip(w3, chain.multi(c3, tick_ttl)):
            v = _w(h, 1, sign=True)
            if v is None:
                st.pop(pid, None)
            elif pid in st:
                st[pid]["ticks"][t] = v
    return st, facts


def ladder(p, s, tokens, asset, side, usd):
    """Pool state -> ladder for `asset`, in dollars. usd: {asset: fair USD price} for the token on the other side. -> (levels, other asset, mid price)"""
    a0, _, d0, _ = tokens[p["t0"]]
    a1, _, d1, _ = tokens[p["t1"]]
    base0 = a0 == asset
    other = a1 if base0 else a0
    q = usd.get(other)
    if (a0 != asset and a1 != asset) or not q:
        return [], other, None
    if s["kind"] == "quoted":
        put, take = ("1", "0") if base0 else ("0", "1")      # put: pay `other`, get the coin. take: pay the coin, get `other`
        out, x0, y0 = [], 0.0, 0.0
        for x, y in s[put if side == "buy" else take]:
            if y - y0 <= 0:
                break
            out.append(((x - x0) * q / (y - y0), (x - x0) * q) if side == "buy" else ((y - y0) * q / (x - x0), (y - y0) * q))
            x0, y0 = x, y
        if not s[put] or not s[take]:
            return [], other, None
        return out, other, (s[put][0][0] * q / s[put][0][1] + s[take][0][1] * q / s[take][0][0]) / 2
    if s["kind"] == "v2":
        x, y = s["r0"] / 10 ** d0, s["r1"] / 10 ** d1
        b, c = (x, y) if base0 else (y, x)
        return v2_ladder(b, c, s["fee"], side, q), other, c / b * q
    raw = s["sqrt"] ** 2 * 10 ** (d0 - d1)          # token1 per token0
    mid = (raw if base0 else 1 / raw) * q
    return v3_ladder(s["sqrt"], s["L"], s["ticks"], s["fee"], d0, d1, base0, side, q, s["lo"], s["hi"]), other, mid


def gas_usd(chain, native_usd, ttl=60, units=220_000):
    """Cost of one swap on this chain in dollars, including the layer-1 data fee where there is one."""
    g = int(chain.rpc("eth_gasPrice", [], ttl), 16)
    l1 = 0
    if chain.info["opstack"]:
        tx = "ab" * 420                             # a swap transaction is about this many bytes
        data = "0x" + S["getL1Fee(bytes)"] + word(32) + word(420) + tx + "00" * (-420 % 32)
        l1 = int(chain.rpc("eth_call", [{"to": "0x420000000000000000000000000000000000000F", "data": data}, "latest"], ttl), 16)
    return dict(gwei=g / 1e9, swap_usd=(g * units + l1) / 1e18 * native_usd, l1_usd=l1 / 1e18 * native_usd)
