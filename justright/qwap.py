"""QWAP, the exchange on the QMS testnet: its pools as an order book, what they are worth, what usually happens next,
what a bot could quote, and the best route for a trade.

QWAP is x*y=k pools with a 0.3% fee. One wallet, the 'keeper', pulls the main pools back to outside prices (with QMS at $0.50)
once they are about 0.5% off. studies/qwap.py measured that on the testnet's own history; the table it made is used here.
"""
import math
from .market import load, median

STUDY = load("qwap_study.json")
FEE, ANCHOR, BAND = 0.003, STUDY["anchor"], STUDY["band_pct"]
NAMES = {"QMS": "WQMS", "WQMS": "WQMS", "USDC": "USDC", "USD": "USDC", "USDT": "USDT", "TETHER": "USDT", "USDT0": "USDT", "ETH": "WETH", "WETH": "WETH", "ETHER": "WETH", "BTC": "WBTC", "WBTC": "WBTC", "BITCOIN": "WBTC"}
KEPT = {frozenset(p.split("/")): k for k, v in (("dollar", ["WQMS/USDC", "WQMS/USDT"]), ("moving", ["WETH/WQMS", "WBTC/WQMS", "WETH/WBTC"])) for p in v}


# ---------------------------------------------------------------- the arithmetic of one pool
def out(x, y, put, fee=FEE):
    """Coins that come out of a pool holding x (what you pay in) and y (what you want), for `put` coins in."""
    z = put * (1 - fee)
    return y * z / (x + z)


def levels(x, y, worth_y, side, steps=(0.1, 0.25, 0.5, 1, 2, 5), fee=FEE):
    """One side of a pool written as an order book for the coin counted by x. worth_y: dollars per coin of y.
    side 'buy': what you pay to take x out. side 'sell': what you get for putting x in.
    Each row: go no further than this price, and you can trade this much in total at this average price."""
    p, rows = y / x * worth_y, []
    for s in steps:
        k = math.sqrt(1 + s / 100)
        if side == "buy":                       # price rises to p*k^2: y grows by k, x shrinks by k
            pay, get = y * (k - 1) / (1 - fee), x * (1 - 1 / k)
            rows.append(dict(price=p * k * k / (1 - fee), usd=pay * worth_y, coins=get, average=pay * worth_y / get))
        else:                                   # price falls to p/k^2
            pay, get = x * (k - 1) / (1 - fee), y * (1 - 1 / k)
            rows.append(dict(price=p / (k * k) * (1 - fee), usd=get * worth_y, coins=pay, average=get * worth_y / pay))
    return rows


def average(x, y, worth_y, side, usd, fee=FEE):
    """Average price for a trade of this many dollars, or None if the pool can't do it."""
    if side == "buy":
        put = usd / worth_y
        return usd / out(y, x, put, fee)
    need = usd / worth_y                         # dollars wanted out, in y
    if need >= y * 0.999:
        return None
    put = x * need / (y - need) / (1 - fee)
    return usd / put


def room(x, y, worth_y, fair, side, limit, fee=FEE):
    """The biggest trade, in dollars, whose average price stays within `limit` (0.01 is 1%) of fair."""
    p = y / x * worth_y
    if side == "buy":
        return max(0.0, (fair * (1 + limit) * (1 - fee) / p - 1) * y / (1 - fee)) * worth_y
    return max(0.0, (1 - fair * (1 - limit) / (p * (1 - fee))) * y) * worth_y


# ---------------------------------------------------------------- what usually happens next
def later(kind, gap_pct, when="1h"):
    """From the study: a pool this far off its fair price is, on average, here later. -> (gap later, chance it was pulled back) or None"""
    for r in STUDY["table"].get(kind, {}).get(when, ()):
        if r["gap_from"] <= gap_pct < r["gap_to"]:
            return r["later"], r["reset"]
    return None


def anchor(pools, eth, btc):
    """QMS in dollars, read four ways. The keeper holds it at $0.50; if the pools no longer agree with that, use their middle instead and say so."""
    worth, seen = {"USDC": 1.0, "USDT": 1.0, "WETH": eth, "WBTC": btc}, []
    for p in pools:
        if "WQMS" in (p["s0"], p["s1"]) and p["x"] > 0 and p["y"] > 0:
            q, o, s = (p["x"], p["y"], p["s1"]) if p["s0"] == "WQMS" else (p["y"], p["x"], p["s0"])
            if worth.get(s) and q > 1000:
                seen.append(o * worth[s] / q)
    if not seen:
        return None, False
    m = median(seen)
    return (ANCHOR, True) if abs(m / ANCHOR - 1) < 0.01 else (m, False)


# ---------------------------------------------------------------- routes
def paths(pools, a, b, hops=3):
    """Every way from coin a to coin b through at most `hops` pools, each pool used once. -> [[(pool index, sells its first coin?), ...]]"""
    found = []

    def go(at, used, way):
        if at == b and way:
            found.append(way)
            return
        if len(way) == hops:
            return
        for i, p in enumerate(pools):
            if i in used or at not in (p["s0"], p["s1"]):
                continue
            to = p["s1"] if at == p["s0"] else p["s0"]
            if to == a and to != b:
                continue
            go(to, used | {i}, way + [(i, at == p["s0"])])
    go(a, frozenset(), [])
    return found


def along(state, way, put, move=False, fee=FEE):
    """Send `put` coins down a path. state: [[x, y], ...]. move=True leaves the pools as they are after the trade."""
    for i, first in way:
        x, y = state[i] if first else state[i][::-1]
        got = out(x, y, put, fee)
        if move:
            state[i] = [x + put, y - got] if first else [y - got, x + put]
        put = got
    return put


def best_route(pools, a, b, put, parts=40):
    """-> (coins out down the best single path, that path, coins out when split, {path number: share}, all paths)"""
    ways, st = paths(pools, a, b), [[p["x"], p["y"]] for p in pools]
    if not ways:
        return None
    one = [along(st, w, put) for w in ways]
    top = max(range(len(ways)), key=lambda i: one[i])
    live, share, total = [list(s) for s in st], {}, 0.0
    good = [i for i in range(len(ways)) if one[i] > 0]
    for _ in range(parts):                       # hand out the trade in small pieces, each to the path that pays most for it now
        i = max(good, key=lambda k: along(live, ways[k], put / parts))
        total += along(live, ways[i], put / parts, True)
        share[i] = share.get(i, 0) + 1 / parts
    return one[top], top, max(total, one[top]), share if total > one[top] else {top: 1.0}, ways


def loops(pools, worth):
    """The best round trip inside QWAP: start with a coin, come back to it with more. -> (names, best size in dollars, profit in dollars, profit rate at a tiny size)"""
    st, best = [[p["x"], p["y"]] for p in pools], None
    for a in {s for p in pools for s in (p["s0"], p["s1"]) if worth.get(s)}:
        for w in paths(pools, a, a):
            tiny = 0.01 / worth[a]
            rate = along(st, w, tiny) / tiny - 1
            if best is None or rate > best[3]:
                size = gain = 0.0
                if rate > 0:                     # profit rises then falls with size: close in on the top
                    lo, hi = 0.0, 1e5 / worth[a]
                    for _ in range(80):
                        m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
                        lo, hi = (lo, m2) if along(st, w, m1) - m1 > along(st, w, m2) - m2 else (m1, hi)
                    size, gain = lo * worth[a], (along(st, w, lo) - lo) * worth[a]
                names = [a]
                for i, first in w:
                    names.append(pools[i]["s1"] if first else pools[i]["s0"])
                best = (names, size, gain, rate)
    return best


# ---------------------------------------------------------------- who traded in the last hour
def flow(swaps, pools, worth, skip):
    """swaps: [(block, pool id, in0, in1, out0, out1, receiver)] -> {pool id: what happened there}. Coins are whole coins."""
    by, P = {}, {p["id"]: p for p in pools}
    for _, pid, i0, i1, o0, o1, to in swaps:
        p = P.get(pid)
        if not p or not worth.get(p["s0"]) or not worth.get(p["s1"]):
            continue
        d = by.setdefault(pid, dict(trades=0, bought=0.0, sold=0.0, biggest=0.0, buys=0, wallets=set()))
        paid0, paid1 = max(i0 - o0, 0) * worth[p["s0"]], max(i1 - o1, 0) * worth[p["s1"]]
        buy = paid1 > paid0                      # paid in the second coin: bought the first
        d["trades"] += 1
        d["buys"] += buy
        d["bought" if buy else "sold"] += max(paid0, paid1)
        d["biggest"] = max(d["biggest"], paid0, paid1)
        if to not in skip:
            d["wallets"].add(to)
    return by


# ---------------------------------------------------------------- the answers
SHOW = {"WQMS": "QMS", "WETH": "ETH", "WBTC": "BTC"}
nice = lambda s: SHOW.get(s, s)
pct = lambda v: f"{v:+.2f}%"


class Qwap:
    """Mixed into Answers. Everything here is testnet: the coins have no real value."""

    def _qwap_read(self, trades=True):
        self.m.need("prices", "qwap", *(["qwap_flow"] if trades else []))
        q = self.m.g("qwap")
        if not q:
            raise self.Ask("QWAP could not be read right now: " + "; ".join(self.m.problems.get("qwap", [])))
        P = [p for p in q["pools"] if p["s0"] and p["s1"] and p["x"] > 0 and p["y"] > 0]
        eth, btc = self.m.price("ETH"), self.m.price("BTC")
        qms, held = anchor(P, eth, btc)
        worth = {"USDC": 1.0, "USDT": 1.0, "WETH": eth, "WBTC": btc, "WQMS": qms}
        if not eth or not btc or not qms:
            raise self.Ask("I could not read the outside price of ETH or BTC just now, so I can't say what QWAP's pools are worth. Try again in a minute.")
        # every pool the same way round: a coin first, dollars or QMS second
        first = lambda p: (p["s0"], p["s1"]) if (p["s1"] in ("USDC", "USDT") and p["s0"] not in ("USDC", "USDT")) or (p["s1"] == "WQMS" and p["s0"] in ("WETH", "WBTC")) or (p["s0"], p["s1"]) in (("WETH", "WBTC"), ("USDT", "USDC")) else (p["s1"], p["s0"])
        rows = []
        for p in P:
            a, b = first(p)
            x, y = (p["x"], p["y"]) if a == p["s0"] else (p["y"], p["x"])
            here, kind = y / x * worth[b], KEPT.get(frozenset((a, b)))
            gap = (here / worth[a] - 1) * 100
            size = x * worth[a] + y * worth[b]
            rows.append(dict(id=p["id"], a=a, b=b, x=x, y=y, here=here, fair=worth[a], gap=gap, usd=size, kind=kind if size > 1000 and held else None, flip=a != p["s0"]))
        rows.sort(key=lambda r: -r["usd"])
        return q, P, worth, held, rows

    def _qwap_frame(self, q, held, *groups):
        lag = self.m.clock() - q["block_time"] if q.get("block_time") else None
        out = dict(last_block_seconds_ago=None if lag is None else round(lag), testnet="These coins have no real value yet.", **self._frame("prices", "qwap", *groups))
        if not held:
            out["warnings"] = ["the pools no longer agree on $0.50 for QMS, so the usual rule may have stopped: fair prices use the middle of the pools, and nothing is said about what comes next"]
        if lag is not None and lag > 120:
            out.setdefault("warnings", []).append(f"the chain's last block is {lag:.0f} seconds old, so these prices may be behind")
        return out

    def _qwap_coin(self, s, what):
        c = NAMES.get(str(s or "").strip().upper())
        if not c:
            raise self.Ask(f"'{what}' must be one of QMS, USDC, USDT, ETH or BTC: the coins with real pools on QWAP.")
        return c

    def _reset_hours(self, r, swaps, top):
        """Dollar pools only: at the pace since the last reset, or of the last hour, how long until the price is far enough off for the keeper to act?"""
        if r["kind"] != "dollar" or not swaps:
            return None
        mine = [(s[0], (s[2] - s[4]) if not r["flip"] else (s[3] - s[5])) for s in swaps if s[1] == r["id"]]       # QMS put in, less QMS taken out
        big = max((i for i, (_, v) in enumerate(mine) if v < -0.001 * r["x"]), default=-1)      # the last reset, if there was one
        since = mine[big + 1:]
        hours = (top - (mine[big][0] if big >= 0 else top - 360)) / 360
        if not since or hours < 0.25:
            return None
        x0 = r["x"] - sum(v for _, v in since)  # what the pool held back then
        pace = (r["gap"] - ((r["x"] * r["y"] / x0 ** 2) / r["fair"] - 1) * 100) / hours if x0 > 0 else 0
        if pace > -0.005 or r["gap"] < -BAND:   # not sliding, or already there
            return 0.0 if r["gap"] <= -BAND else None
        return min(48.0, (BAND + r["gap"]) / -pace)

    def qwap(self, usd=None, max_cost_pct=1, top=8):
        lim = self._num(max_cost_pct, "max_cost_pct", 0.31, 20, 1) / 100
        usd = self._num(usd, "usd", 0.01, 1e9) if usd is not None else None
        q, P, worth, held, R = self._qwap_read()
        F = self.m.g("qwap_flow")
        sw = F.get("swaps", [])
        fl = flow(sw, P, worth, {p["id"].lower() for p in q["pools"]} | {self.QWAP_ROUTER.lower()})
        r4 = lambda v, n=6: None if v is None else float(f"{v:.{n}g}")
        rows = []
        for r in R:
            nxt, f = later(r["kind"], r["gap"]) if r["kind"] else None, fl.get(r["id"])
            row = dict(pool=f"{nice(r['a'])}/{nice(r['b'])}", price_here=r4(r["here"]), fair_price=r4(r["fair"]), off_by_pct=round(r["gap"], 2), pool_usd=round(r["usd"], 2 if r["usd"] < 100 else None),
                       just_right_buy_usd=round(room(r["x"], r["y"], worth[r["b"]], r["fair"], "buy", lim), 2 if r["usd"] < 100 else None), just_right_sell_usd=round(room(r["x"], r["y"], worth[r["b"]], r["fair"], "sell", lim), 2 if r["usd"] < 100 else None))
            if usd:
                a, s = average(r["x"], r["y"], worth[r["b"]], "buy", usd), average(r["x"], r["y"], worth[r["b"]], "sell", usd)
                row.update(your_buy_costs_pct=round((a / r["fair"] - 1) * 100, 2), your_sell_costs_pct=None if s is None else round((1 - s / r["fair"]) * 100, 2))
            if nxt:
                row.update(usually_off_by_in_an_hour_pct=round(nxt[0], 2), chance_pulled_back_within_an_hour=nxt[1])
                h = self._reset_hours(r, sw, F.get("to"))
                if h is not None:
                    row["next_reset_in_about_hours"] = round(h, 1)
            elif r["kind"]:
                row["note"] = "further off than anything in the past month's readings"
            elif not r["kind"] and r["usd"] < 1000:
                row["note"] = "nearly empty: the keeper does not look after it"
            if f:
                row["last_hour"] = dict(trades=f["trades"], wallets=len(f["wallets"]), bought_usd=round(f["bought"], 2), sold_usd=round(f["sold"], 2), share_of_trades_buying=round(f["buys"] / f["trades"], 2), biggest_trade_usd=round(f["biggest"], 2))
            rows.append(row)
        L = loops(P, worth)
        want = usd or 100
        fits = [x for x in rows if x["just_right_buy_usd"] >= want]
        trap = [x["pool"] for x in rows if x["just_right_buy_usd"] < 1]
        off = max((x for x in rows if "usually_off_by_in_an_hour_pct" in x), key=lambda x: abs(x["off_by_pct"]), default=None)
        text = f"{len(fits)} of {len(rows)} pools of known coins can take a ${want:,.0f} buy for under {lim:.1%}."
        if off:
            coin = off["pool"].split("/")[0]
            text += f" Furthest from fair: {coin} in {off['pool']} is {abs(off['off_by_pct']):.2f}% {'cheap' if off['off_by_pct'] < 0 else 'dear'}, and an hour later it is usually {abs(off['usually_off_by_in_an_hour_pct']):.2f}% {'cheap' if off['usually_off_by_in_an_hour_pct'] < 0 else 'dear'}."
        if trap:
            text += f" Stay out of {', '.join(trap[:4])}: nearly empty."
        pays = bool(L and L[3] > 0 and L[2] >= 0.01)
        text += (f" A round trip pays: {' > '.join(nice(s) for s in L[0])}, about ${L[2]:,.2f} on ${L[1]:,.0f}." if pays else " No round trip inside QWAP pays after fees.")
        t = sum(f["trades"] for f in fl.values())
        return dict(answer=text, pools=rows[:max(1, int(top))], last_hour=dict(trades=t, dollars=round(sum(f["bought"] + f["sold"] for f in fl.values()), 2), complete=F.get("whole", False)) if F else None,
                    round_trip=dict(path=[nice(s) for s in L[0]], pays=pays, before_size_pct=round(L[3] * 100, 3), best_size_usd=round(L[1], 2), profit_usd=round(L[2], 2)) if L else None, pools_on_qwap=q["count"], pools_of_unknown_coins=q["count"] - len(P),
                    how="Each pool is x*y=k with a 0.3% fee, read from the chain. Fair is the outside price for ETH and BTC, and $0.50 for QMS, because that is where one wallet keeps pulling the main pools back to once they are about 0.5% off. 'Usually in an hour' is the average of what happened over the past month.", **self._qwap_frame(q, held, "qwap_flow"))

    def _qwap_pool(self, a, b, R):
        r = next((r for r in R if {r["a"], r["b"]} == {a, b}), None)
        if not r:
            raise self.Ask(f"QWAP has no pool of {nice(a)} and {nice(b)}. Pools: " + ", ".join(f"{nice(r['a'])}/{nice(r['b'])}" for r in R) + ". For a trade between any two coins ask 'qwap_route'.")
        return r

    def qwap_book(self, coin, paid_in="USDC", usd=None, coin_share_pct=50):
        a, b = self._qwap_coin(coin, "coin"), self._qwap_coin(paid_in, "paid_in")
        if a == b:
            raise self.Ask("'coin' and 'paid_in' must be two different coins.")
        usd = self._num(usd, "usd", 0.01, 1e7) if usd is not None else None
        share = self._num(coin_share_pct, "coin_share_pct", 0, 100, 50)
        q, P, worth, held, R = self._qwap_read()
        r = self._qwap_pool(a, b, R)
        F = self.m.g("qwap_flow")
        x, y, gap = (r["x"], r["y"], r["gap"]) if r["a"] == a else (r["y"], r["x"], (r["fair"] / r["here"] - 1) * 100)
        fair, wb = worth[a], worth[b]
        here, g = y / x * wb, lambda v: float(f"{v:.6g}")
        side = lambda s: [dict(price=g(l["price"]), usd=round(l["usd"], 2), average_price=g(l["average"])) for l in levels(x, y, wb, s)]
        # what the coin is likely worth here in an hour, and how wrong that usually is
        n = later(r["kind"], r["gap"]) if r["kind"] else None
        miss = STUDY["forecast_miss_bps"]["1h"]["the table"] / 1e4
        out_ = dict(coin=nice(a), paid_in=nice(b), price_now=g(here), fair_price=g(fair), off_by_pct=round(gap, 2), buy_side=side("buy"), sell_side=side("sell"))
        quotes, text = [], f"{nice(a)} on QWAP: buy from ${g(here / (1 - FEE)):,}, sell at ${g(here * (1 - FEE)):,}, fair ${g(fair):,} ({pct(gap)} off)."
        if n:
            exp = here * (1 + ((n[0] - r["gap"]) if r["a"] == a else (r["gap"] - n[0])) / 100)
            lean = -(share - 50) / 50 * miss          # holding a lot already: accept less, pay less. Holding little: the other way
            mid = exp * (1 + lean)
            lo, hi = mid * (1 - miss), mid * (1 + miss)
            big = []
            for s in ([usd] if usd else [10, 100, 1000]):
                pb, ps = average(x, y, wb, "buy", s), average(x, y, wb, "sell", s)
                if ps is None or pb / here > 1.03 or ps / here < 0.97:
                    big.append(s)               # the pool itself falls apart at this size: beating it would mean nothing
                    continue
                ask, bid = pb * (1 - 1e-4), ps * (1 + 1e-4)       # one hundredth of a percent better than the pool
                quotes.append(dict(size_usd=s, sell_at=g(ask) if ask >= hi else None, buy_at=g(bid) if bid <= lo else None, room_selling_bps=round((ask / hi - 1) * 1e4, 1), room_buying_bps=round((lo / bid - 1) * 1e4, 1)))
            k = quotes[len(quotes) // 2] if quotes else None
            if k:
                text += f" To beat the pool on ${k['size_usd']:,.0f} and still have a cushion: " + (f"buy at ${k['buy_at']:,}" if k["buy_at"] else "leave the buy side empty") + ", " + (f"sell at ${k['sell_at']:,}." if k["sell_at"] else "leave the sell side empty.")
            elif big:
                text += f" No quotes at ${big[0]:,.0f}: that is more than this pool can price. Try about ${room(x, y, wb, fair, 'buy', 0.01):,.0f} or less."
            out_.update(likely_price_in_an_hour=g(exp), usual_miss_bps=round(miss * 1e4, 1), quotes=quotes, coin_share_pct=share)
        else:
            text += " No quotes: nothing is known about what this pool usually does next."
        own = STUDY["owning_a_pool"].get(f"{r['a']}/{r['b']}")
        if own:
            out_["owning_this_pool"] = dict(earns_pct_year=own["fees_pct_year"], price_moves_cost_pct_year=own["lost_to_price_moves_pct_year"], worth_it=own["fees_pct_year"] > own["lost_to_price_moves_pct_year"])
        f = flow(F.get("swaps", []), P, worth, set()).get(r["id"])
        if f:
            z = (f["bought"], f["sold"]) if r["a"] == a else (f["sold"], f["bought"])
            out_["last_hour"] = dict(trades=f["trades"], bought_usd=round(z[0], 2), sold_usd=round(z[1], 2), biggest_trade_usd=round(f["biggest"], 2))
        return dict(answer=text, **out_, how="QWAP has no order book, so the pool's curve is written as one: trade no further than a price and you get that many dollars done. Quotes sit just inside the pool's own price after its 0.3% fee, and are left out when the likely price an hour later would eat the gain. They are for apps that take limit orders or private quotes; the pool itself takes none.", **self._qwap_frame(q, held, "qwap_flow"))

    def qwap_route(self, sell, buy, usd=100, max_loss_pct=None):
        a, b = self._qwap_coin(sell, "sell"), self._qwap_coin(buy, "buy")
        if a == b:
            raise self.Ask("'sell' and 'buy' must be two different coins.")
        usd = self._num(usd, "usd", 0.01, 1e7, 100)
        q, P, worth, held, R = self._qwap_read(False)
        put = usd / worth[a]
        z = best_route(P, a, b, put)
        if not z:
            raise self.Ask(f"QWAP has no route from {nice(a)} to {nice(b)}.")
        got, top, split_, share, ways = z
        cost = lambda v: (1 - v * worth[b] / usd) * 1e4

        def names(w):
            n = [a]
            for i, first in w:
                n.append(P[i]["s1"] if first else P[i]["s0"])
            return " > ".join(nice(s) for s in n)
        st = [[p["x"], p["y"]] for p in P]
        each = sorted(((cost(along(st, w, put)), i) for i, w in enumerate(ways)), key=lambda v: v[0])
        # would waiting an hour help? add up what each pool on the way usually does
        K, wait = {frozenset((r["a"], r["b"])): r for r in R}, 0.0
        for i, first in ways[top]:
            r = K[frozenset((P[i]["s0"], P[i]["s1"]))]
            n = later(r["kind"], r["gap"]) if r["kind"] else None
            if n:
                selling_a = (P[i]["s0"] if first else P[i]["s1"]) == r["a"]
                wait += (n[0] - r["gap"]) * 100 * (1 if selling_a else -1)
        gain = (split_ / got - 1) * 1e4
        text = f"Best way to turn ${usd:,.0f} of {nice(a)} into {nice(b)}: {names(ways[top])}, about {got:,.6g} {nice(b)}, {abs(cost(got)) / 100:.2f}% {'under' if cost(got) >= 0 else 'over'} fair value."
        # the most that goes down this route while losing under 1% on the way
        lo, hi = 0.0, 1e7 / worth[a]
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if mid and along([list(s) for s in st], ways[top], mid) * worth[b] >= mid * worth[a] * 0.99 else (lo, mid)
        fits = lo * worth[a]
        if cost(split_) > 200:
            text = f"Too much for QWAP at once: ${usd:,.0f} of {nice(a)} into {nice(b)} would lose about {cost(split_) / 100:.0f}% even on the best route" + (f". About ${fits:,.0f} fits for under 1%." if fits >= 1 else ", and no size does it for under 1% right now.")
        else:
            if gain >= 1 and len(share) > 1:
                text += f" Splitting it across {len(share)} routes gets {gain / 100:.2f}% more."
            if wait >= 8:
                text += f" If it can wait, prices are usually about {wait / 100:.2f}% better for you in an hour."
            elif wait <= -8:
                text += f" Don't wait: prices are usually about {-wait / 100:.2f}% worse for you in an hour."
        safe = self._num(max_loss_pct, "max_loss_pct", 0.01, 20, 0.5) / 100
        W = STUDY["waiting"]["dollar" if all(P[i]["s0"] in ("USDC", "USDT") or P[i]["s1"] in ("USDC", "USDT") for i, _ in ways[top]) else "moving"]["8"]
        return dict(answer=text, get=float(f"{got:.8g}"), cost_bps=round(cost(got), 1), route=names(ways[top]), pools=[P[i]["id"] for i, _ in ways[top]], token_path=self._token_path(P, ways[top], a), router=self.QWAP_ROUTER, accept_no_less_than=float(f"{got * (1 - safe):.8g}"),
                    split=[dict(route=names(ways[i]), share_pct=round(s * 100, 1)) for i, s in sorted(share.items(), key=lambda v: -v[1])] if gain >= 1 and len(share) > 1 else None, split_gain_bps=round(gain, 1), just_right_usd=round(fits, 2),
                    other_routes=[dict(route=names(ways[i]), cost_bps=round(c, 1)) for c, i in each[1:4]], waiting_an_hour_bps=round(wait, 1), waiting_tested=dict(right=W["helped"], saved_bps=W["saved_bps"], cases=W["times"]),
                    how="Every route through up to three pools, worked out from the pools' own balances. A split needs one transaction per route. This tool only reads: it cannot send a trade.", **self._qwap_frame(q, held))

    @staticmethod
    def _token_path(P, way, a):
        ids = []
        for i, first in way:
            ids += [P[i]["t0"] if first else P[i]["t1"], P[i]["t1"] if first else P[i]["t0"]]
        return ids[:1] + ids[1::2]
