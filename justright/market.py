"""Joins every feed into one picture. The requests it makes depend only on the clock and the fixed basket, never on the question."""
import concurrent.futures as cf, json, math, pathlib, pkgutil, re, statistics as st, threading, time
from collections import deque
from urllib.parse import urlsplit
from . import sources as src
from .evm import MULTICALL3, addr, keccak256, sel, word
from .fetch import Fetcher
from .ladder import book, cost_bps, max_size, merge
from .pools import MAIN, QUOTED, STABLE, Chain, _w, gas_usd, ladder as pool_ladder, read_chain, read_quoted

HOME = pathlib.Path.home() / ".justright"
QMS_RPC, QWAP_ROUTER, QWAP_FACTORY = "https://rpc.testnet.qms.finance", "0x59Ca63b6C1e0B42377edB27d93AA9c1a211f1cb1", "0x2654735749d263ae355565a448d75c7d4184646b"
SWAP = "0x" + keccak256(b"Swap(address,uint256,uint256,uint256,uint256,address)").hex()
TTL = dict(prices=60, books=60, pools=60, gas=120, bridges=1800, history=1800, lending=1800, safety=21600, context=3600, qwap=20, qwap_flow=20, funding_history=21600, wallets=1800, kinds=43200, stock_books=60)


def load(name):
    """Read a shipped data file. Works from a folder, an installed package or a single .pyz file."""
    return json.loads(pkgutil.get_data(__package__, "data/" + name).decode("utf-8"))


def median(v):
    return st.median(v) if v else None


class Market:
    def __init__(self, cache_dir=None, offline=False, fetcher=None, clock=time.time):
        self.reg = load("registry.json")
        hosts = src.hosts() | {urlsplit(u).hostname for c in self.reg["chains"].values() for u in c["rpc"]}
        pace = {"api.hyperliquid.xyz": 0.05, "api.dexscreener.com": 0.2, "community-api.coinmetrics.io": 0.7, "api.coingecko.com": 1.0, "www.okx.com": 0.06, "api.kraken.com": 0.05, "api.pacifica.fi": 0.15, "aggregator-api.kyberswap.com": 1.1, "api.paraswap.io": 1.1}
        self.f = fetcher or Fetcher(hosts, cache_dir or HOME / "cache", offline, pace, budget={"api.hyperliquid.xyz": (1100, src.hl_cost)})
        self.clock, self.got, self.when, self.locks, self.problems = clock, {}, {}, {}, {}
        self.ticks, self.level, self.asked, self.gaps, self.memo = deque(maxlen=120), {}, {}, {}, {}
        self.extra = set()                  # coins added with live=true, by the caller's own choice
        self.wanted_before = {}             # and the time before that, to tell a busy bot from a single question
        self.building, self.quiet = {}, threading.local()
        self.wanted = {}                    # when each group was last needed for a question
        self.swaps = deque()                # trades on QWAP in the last hour, topped up a few blocks at a time
        self.lock = threading.Lock()

    def forget(self):
        """Let go of everything read so far, to give the memory back. The next question reads what it needs again (slow-moving things come from the disk copy)."""
        with self.lock:
            locks = list(self.locks.values())
        for k in locks:
            k.acquire()                         # never in the middle of a reading
        try:
            for d in (self.got, self.when, self.problems, self.memo, self.level, self.asked):
                d.clear()
            self.ticks.clear()
            self.swaps.clear()
            self.f.mem.clear()
        finally:
            for k in locks:
                k.release()

    # ------------------------------------------------ groups
    def need(self, *groups, early=0.0):
        """Make sure these groups are fresh. Several at once run side by side.
        early: used by the always-on copy to renew things before they run out (0.4 = with 40% of their time left), so nobody waits."""
        if not early and not getattr(self.quiet, "on", False):
            now = self.clock()
            for g in groups:
                if now - self.wanted.get(g, now) > 5:
                    self.wanted_before[g] = self.wanted[g]
                self.wanted[g] = now
        # In waves, most important first. All at once would overload a small machine and make good servers look dead.
        rest = dict.fromkeys(groups)
        if "pools" in rest:
            rest["safety"] = None               # prices of the lesser-known dollars come from there
        waves = [["prices"], ["books", "safety", "kinds"], ["stock_books"], ["pools", "gas"], ["history", "bridges", "qwap", "context"], ["funding_history", "lending", "wallets", "qwap_flow"]]
        waves = [[g for g in w if g in rest] for w in waves]
        if set(groups) & {"stock_books", "books", "pools", "gas", "qwap", "qwap_flow", "context", "history", "funding_history"}:
            waves[0] = ["prices"]
        stale = [g for g in ("books", "pools") if g in groups and (g not in self.when or self.clock() - self.when[g] >= TTL[g] * (1 - early))]
        stop = threading.Event()
        if stale:
            t = threading.Thread(target=self._tick, args=(stop,), daemon=True)
            t.start()
        for wave in waves:
            if len(wave) == 1:
                self._group(wave[0], early)
            elif wave:
                with cf.ThreadPoolExecutor(len(wave)) as ex:
                    list(ex.map(lambda g: self._group(g, early), wave))
        if stale:
            stop.set()
            t.join(12)
            self._level()
        return self

    # ------------------------------------------------ one clock
    # Books and pools are read over many seconds, and prices move meanwhile. So one whole price list is read
    # every second or two while the rest loads, and each reading is compared with the price at its own moment.
    def _tick(self, stop=None):
        while True:
            a = self.f.get(src.CLOCK, ttl=0, max_stale=0, tries=1, timeout=6)
            d = {}
            for x in a.data if a.ok and isinstance(a.data, list) else ():
                if isinstance(x, dict) and str(x.get("symbol")).endswith("USDT"):
                    c, m = src.coin(x["symbol"][:-4])
                    b, k = src.num(x.get("bidPrice"), 0), src.num(x.get("askPrice"), 0)
                    if c and 0 < b <= k:
                        d[c] = (b + k) / 2 / m
            if d:
                self.ticks.append((a.at, d))
            if stop is None or stop.wait(1.2):
                return

    def _ref(self, c, t):
        """Binance price of c at moment t, straight line between readings."""
        v = [(at, d[c]) for at, d in list(self.ticks) if c in d]
        if not v:
            return None
        lo, hi = [x for x in v if x[0] <= t], [x for x in v if x[0] > t]
        if not lo or not hi:
            return (lo[-1] if lo else hi[0])[1]
        (a, p), (b, q) = lo[-1], hi[0]
        return p + (q - p) * (t - a) / (b - a)

    def _level(self):
        """How the fair price sits against Binance: the middle of every spot book, each compared at its own moment."""
        P, k = self.g("prices"), {}
        for (v, c), b in self.g("books").items():
            if v.endswith(" spot"):
                r = self._ref(c, b["at"])
                if r:
                    k.setdefault(c, []).append(b["mid"] / r)
        usdt = P.get("rate", {}).get("USDT", 1.0)
        self.level = {c: median(v) for c, v in k.items() if len(v) >= 3 and abs(median(v) / usdt - 1) < 0.01}

    def price_at(self, c, t):
        r = self._ref(c, t) if t and c in self.level else None
        return r * self.level[c] if r else self.price(c)

    def _group(self, g, early=0.0):
        with self.lock:
            lk = self.locks.setdefault(g, threading.Lock())
        tag = (g, tuple(sorted(self.extra)) if g in ("books", "history", "funding_history") else ())
        if not early and tag in self.got and self.got.get(g) is self.got[tag] and self.clock() - self.when[tag] < TTL[g]:
            return                              # still good: don't queue behind someone who is renewing it
        with lk:
            if tag in self.got and self.clock() - self.when[tag] < TTL[g] * (1 - early):
                self.got[g] = self.got[tag]
                self.when[g] = self.when[tag]
                return
            self.building[g] = []               # the old list stays readable until the new one is complete
            try:
                self.got[g] = self.got[tag] = getattr(self, "_" + g)()
            except Exception as e:          # one broken group must never take the rest down
                self.building[g].append(f"{type(e).__name__}: {e}"[:160])
                self.got.setdefault(g, {})
                self.got[tag] = self.got[g]
            self.problems[g] = self.building.pop(g)
            self.when[tag] = self.when[g] = self.clock()

    def g(self, name):
        return self.got.get(name) or {}

    def age(self, g):
        return round(self.clock() - self.when[g]) if g in self.when else None

    def _bad(self, g, what, why):
        now = self.building.get(g)
        (self.problems.setdefault(g, []) if now is None else now).append(f"{what}: {why}"[:140])

    # ------------------------------------------------ prices and funding, whole lists
    def _prices(self):
        def one(item):
            name, (urls, parse) = item
            got = []
            for u in urls:
                u = u() if callable(u) else u
                a = self.f.get(*(u if isinstance(u, tuple) else (u, None)), ttl=45, max_stale=900)
                got.append(a)
            if not got[0].ok:
                self._bad("prices", name, got[0].error)
                return name, [], None
            rows, bad = [], 0
            try:
                for r in parse([a.data for a in got]):
                    if r:
                        rows.append(r)
            except Exception as e:
                self._bad("prices", name, f"could not be read ({type(e).__name__})")
            if got[0].stale:
                self._bad("prices", name, f"old copy, {got[0].age:.0f}s")
            return name, rows, got[0].at
        with cf.ThreadPoolExecutor(26) as ex:
            res = list(ex.map(one, [*src.PERP.items(), *src.SPOT.items()]))
        perps = [r for n, rows, _ in res if n in src.PERP for r in rows]
        spots = [r for n, rows, _ in res if n in src.SPOT for r in rows]
        rate = {"USD": 1.0}
        for s in ("USDT", "USDC"):
            v = [r["last"] for r in spots if r["coin"] == s and r["quote"] == "USD" and 0.5 < r["last"] < 1.5]
            rate[s] = median(v) or 1.0
        fair = self._fair(spots, perps, rate)
        for r in perps:
            q = rate["USDT"] if r["venue"] in ("Binance", "Bybit", "OKX", "Bitget", "Gate", "KuCoin", "Aster") else 1.0
            for k in ("mark", "index", "bid", "ask"):
                if r[k]:
                    r[k] *= q
            r["rate"] = q
        good, odd = [], 0
        for r in perps:
            p = fair.get(r["coin"])
            if p and abs(r["mark"] / p["price"] - 1) < 0.08:
                good.append(r)
            else:
                odd += 1
        by = {}
        for r in good:
            k, o = (r["venue"], r["coin"]), by.get((r["venue"], r["coin"]))
            if o is None or (r["vol"] or 0) > (o["vol"] or 0):
                by[k] = r
        sp = {}
        for r in spots:
            p = fair.get(r["coin"])
            if p and abs(r["last"] * rate[r["quote"]] / p["price"] - 1) < 0.05:
                r["rate"] = rate[r["quote"]]
                o = sp.get((r["venue"], r["coin"]))
                if o is None or (r["vol"] or 0) > (o["vol"] or 0):
                    sp[(r["venue"], r["coin"])] = r
        return dict(fair=fair, perps=by, all_perps=good, spots=sp, rate=rate, dropped=odd, feeds={n: at for n, _, at in res}, silent=[n for n, rows, _ in res if not rows], rows=len(perps) + len(spots))

    @staticmethod
    def _fair(spots, perps, rate):
        """Fair price: the middle of all independent readings, after throwing out a different coin that shares the ticker."""
        seen = {}
        for r in spots:
            p = (r["bid"] + r["ask"]) / 2 if r["bid"] and r["ask"] else r["last"]
            seen.setdefault(r["coin"], []).append((p * rate[r["quote"]], r["vol"] or 0, r["venue"], "spot"))
        for r in perps:
            q = rate["USDT"] if r["venue"] in ("Binance", "Bybit", "OKX", "Bitget", "Gate", "KuCoin", "Aster") else 1.0
            seen.setdefault(r["coin"], []).append(((r["index"] or r["mark"]) * q, r["vol"] or 0, r["venue"], "futures"))
        out = {}
        for c, v in seen.items():
            v = [x for x in v if x[0] > 0]
            if not v:
                continue
            best = max(v, key=lambda x: sum(y[1] + 1 for y in v if abs(y[0] / x[0] - 1) < 0.03))
            near = [x for x in v if abs(x[0] / best[0] - 1) < 0.03]
            mid = st.median(x[0] for x in near)
            near = [x for x in near if abs(x[0] / mid - 1) < 0.015] or near
            big = [x for x in near if x[1] >= 50_000] or near
            mid = st.median(x[0] for x in big)
            out[c] = dict(price=mid, readings=len(near), odd=len(v) - len(near), spread_bps=round((st.quantiles([x[0] for x in near], n=10)[-1] / st.quantiles([x[0] for x in near], n=10)[0] - 1) * 1e4, 1) if len(near) > 3 else None,
                          vol=sum(x[1] for x in near), spot_vol=sum(x[1] for x in near if x[3] == "spot"))
        return out

    def price(self, c):
        if c in self.level and self.ticks and c in self.ticks[-1][1]:
            return self.ticks[-1][1][c] * self.level[c]
        p = self.g("prices").get("fair", {}).get(c)
        if p and (c not in STABLE or c in MAIN or p["readings"] >= 5):
            return p["price"]
        d = (self.g("safety").get("dollars") or {}).get(c, {}).get("price")
        return d or (1.0 if c in MAIN else None)      # never assume a lesser-known dollar is worth a dollar

    # ------------------------------------------------ order books, fixed basket
    def basket(self):
        return [*src.BASKET, *src.STOCKS, *sorted(self.extra - set(src.BASKET) - set(src.STOCKS))]

    def every_book(self):
        """The fixed basket's books plus, when they are loaded, the stock set's."""
        return {**self.g("stock_books"), **self.g("books")}

    def _books(self):
        return self._read_books(self.basket())

    def _stock_books(self):
        """Books for a fixed set of well-known stocks and indexes. Asked for as a set, so no server sees which one you meant."""
        return self._read_books(src.STOCK_SET, spot=False, group="stock_books")

    def _kinds(self):
        with cf.ThreadPoolExecutor(7) as ex:
            got = dict(zip(src.KIND_FEEDS, ex.map(lambda u: self.f.get(u, ttl=40000, max_stale=604800, timeout=25).data, src.KIND_FEEDS.values())))
        for v, d in got.items():
            if d is None:
                self._bad("kinds", v, "no answer")
        return src.kinds({v: d for v, d in got.items() if d is not None})

    def kind(self, r):
        """crypto, stock, index, commodity, fx or pre-ipo. Markets that only exist on Hyperliquid's builder venues are stocks unless we know better."""
        k = self.g("kinds").get(r["coin"])
        return k or ("stock" if r["venue"].startswith("Hyperliquid ") else "crypto")

    def daily_volume(self, rows, days):
        """Dollar volume by day for these markets. -> {(venue, sym): {day: dollars}}"""
        now = int(self.clock() // 86400)
        a, b = (now - days) * 86400000, now * 86400000 - 1       # whole days only: today is not finished

        def one(r):
            url, read = src.CANDLES[r["venue"]]
            u = url(r["sym"], a, b)
            x = self.f.get(*(u if isinstance(u, tuple) else (u, None)), ttl=21600, max_stale=172800, timeout=15)
            try:
                return (r["venue"], r["sym"]), {d: v for d, v in read(x.data) if now - days <= d < now}
            except (TypeError, KeyError, ValueError, IndexError):
                self._bad("history_days", f"{r['venue']} {r['coin']}", x.error or "wrong shape")
                return (r["venue"], r["sym"]), None
        self.problems["history_days"] = []
        with cf.ThreadPoolExecutor(24) as ex:
            return {k: v for k, v in ex.map(one, rows) if v is not None}

    def _read_books(self, coins, spot=True, group="books"):
        P = self.g("prices")
        if not P:
            return {}
        a = self.f.get(src.OKX_SIZES, ttl=86400)
        okx = {x["instId"].split("-")[0]: src.num(x["ctVal"], 0) * src.num(x.get("ctMult"), 1) for x in a.data["data"] if x["instId"].endswith("-USDT-SWAP")} if a.ok else {}
        jobs = []
        for v, (url, parse) in src.BOOKS.items():
            spot_v = v.endswith(" spot")
            if spot_v and not spot:
                continue
            for c in coins:
                r = P["spots" if spot_v else "perps"].get((v, c))
                if r and (c != "USDC" or (spot_v and r["quote"] == "USDT")):
                    lot = okx.get(r["sym"], 0) if v == "OKX" else r.get("lot", 1.0)
                    if lot:
                        jobs.append((v, c, url(r["sym"]), parse, r, lot))

        def one(j):
            v, c, u, parse, r, lot = j
            got = [self.f.get(*(w if isinstance(w, tuple) else (w, None)), ttl=45, max_stale=120, timeout=8) for w in (u if isinstance(u, list) else [u])]
            a = got[0]
            if not all(g.ok for g in got):      # half a book looks like a thin market, so half is not good enough
                return (v, c), None, next(g.error for g in got if not g.ok) or "only part of the book came"
            try:
                b, s = parse(*(g.data for g in got))
                fee = (r.get("fee") if r.get("fee") is not None else src.FEES[v][0]) / 1e4
                k = r["rate"] / r["mult"]
                asks, bids = book(s, lot * r["mult"], fee, "buy", k), book(b, lot * r["mult"], fee, "sell", k)
                if not asks or not bids:
                    return (v, c), None, "empty book"
                mid = (asks[0][0] / (1 + fee) + bids[0][0] / (1 - fee)) / 2
                fair = P["fair"][c]["price"]
                if bids[0][0] / (1 - fee) > asks[0][0] / (1 + fee) * 1.0005 or abs(mid / fair - 1) > 0.03:
                    return (v, c), None, "book does not match the market price"
                return (v, c), dict(buy=asks, sell=bids, mid=mid, fee=fee * 1e4, at=a.at), None
            except Exception as e:
                return (v, c), None, type(e).__name__
        place = {c: i for i, c in enumerate(coins)}
        jobs.sort(key=lambda j: place[j[1]])    # take turns between exchanges instead of queueing at one door
        out = {}
        for c in coins:
            self.asked.pop(c, None)
        for v, c, *_ in jobs:
            self.asked.setdefault(c, set()).add(v)
        with cf.ThreadPoolExecutor(32) as ex:
            for k, b, err in ex.map(one, jobs):
                if b:
                    out[k] = b
                else:
                    self._bad(group, " ".join(k), err)
        if spot:                                # these two are read for the fixed basket in one go
            for v, fn in (("Orderly", self._orderly_books), ("GMX", self._gmx_books)):
                rows = {c: P["perps"][(v, c)] for c in coins if (v, c) in P["perps"]}
                if rows:
                    for c in rows:
                        self.asked.setdefault(c, set()).add(v)
                    try:
                        out.update(fn(rows, P))
                    except Exception as e:
                        self._bad(group, v, f"{type(e).__name__}: {e}")
        return out

    def _orderly_books(self, rows, P):
        """All the basket's books over one connection to Orderly's public stream."""
        at, got = self.f.stream(src.ORDERLY, [dict(id=c, event="request", params=dict(type="orderbook", symbol=f"PERP_{r['sym']}_USDC")) for c, r in rows.items()], lambda d: d.get("event") == "request", len(rows))
        out, fee = {}, src.FEES["Orderly"][0] / 1e4
        for d in got:
            c = d.get("id")
            if c not in rows or not d.get("success") or not isinstance(d.get("data"), dict):
                continue
            k = rows[c]["rate"] / rows[c]["mult"]
            asks, bids = book(d["data"].get("asks") or [], rows[c]["mult"], fee, "buy", k), book(d["data"].get("bids") or [], rows[c]["mult"], fee, "sell", k)
            if not asks or not bids:
                continue
            mid = (asks[0][0] / (1 + fee) + bids[0][0] / (1 - fee)) / 2
            if bids[0][0] / (1 - fee) <= asks[0][0] / (1 + fee) * 1.0005 and abs(mid / P["fair"][c]["price"] - 1) < 0.03:
                out[("Orderly", c)] = dict(buy=asks, sell=bids, mid=mid, fee=fee * 1e4, at=at)
        for c in rows:
            if ("Orderly", c) not in out:
                self._bad("books", "Orderly " + c, "no usable book")
        return out

    def _gmx_books(self, rows, P):
        """GMX trades against a pool, and its price gets worse with size by a rule in its contract. We ask that contract for the same list of
        sizes for every basket coin, both ways, and write the answers down as a book."""
        call, jobs = sel("getExecutionPrice(address,address,((uint256,uint256),(uint256,uint256),(uint256,uint256)),uint256,uint256,int256,int256,bool)"), []
        for c, r in rows.items():
            for side in (True, False):
                for s in src.GMX_SIZES:
                    jobs.append((c, side, s, (src.GMX_READER, call + word(src.GMX_STORE) + word(r["gmx"]["market"]) + "".join(word(p) for p in r["gmx"]["prices"]) + word(0) + word(0) + word(int(s) * 10 ** 30) + word(0) + word(int(side)))))
        at, res, out = time.time(), Chain("Arbitrum", self.reg["chains"]["Arbitrum"], self.f).multi([j[3] for j in jobs], 45, 160), {}
        lad = {}
        for (c, long_, s, _), h in zip(jobs, res):
            v, good = _w(h, 0, sign=True), _w(h, 2)
            row = lad.setdefault((c, long_), [])
            if v is None or s > rows[c]["gmx"]["free"][0 if long_ else 1] or row and row[-1] is None:
                row.append(None)                # past what the pool will take
                continue
            cost = (-v / 1e30 / s * 1e4 + src.GMX_FEE[bool(good)]) / 1e4
            row.append((s, s / (rows[c]["mark"] * (1 + cost if long_ else 1 - cost))))
        for c, r in rows.items():
            b = {}
            for long_, name in ((True, "buy"), (False, "sell")):
                x0 = y0 = 0.0
                b[name] = []
                for x in lad[(c, long_)]:
                    if not x or x[1] <= y0:
                        break
                    b[name].append(((x[0] - x0) / (x[1] - y0), x[0] - x0))
                    x0, y0 = x
            if b["buy"] and b["sell"]:
                out[("GMX", c)] = dict(b, mid=r["mark"], fee=src.GMX_FEE[False], at=at)
            else:
                self._bad("books", "GMX " + c, "the pool takes less than $1,000 one way")
        return out

    # ------------------------------------------------ pools on 17 chains
    def _pools(self):
        usd = {t[0]: self.price(t[0]) for c in self.reg["tokens"].values() for t in c.values()}

        def one(n):
            ps = [p for p in self.reg["pools"] if p["chain"] == n]
            ch, ask = Chain(n, self.reg["chains"][n], self.f), [p for p in ps if p["kind"] in QUOTED]
            try:
                st_, facts = read_chain(ch, [p for p in ps if p["kind"] not in QUOTED], ttl=45)
                try:
                    st_.update(read_quoted(ch, ask, self.reg["tokens"][n], usd))
                except Exception as e:
                    self._bad("pools", n + " Curve and Fluid", e)
                return n, st_, facts
            except Exception as e:
                self._bad("pools", n, e)
                return n, {}, {}
        with cf.ThreadPoolExecutor(17) as ex:
            res = list(ex.map(one, self.reg["chains"]))
        return dict(state={k: v for _, s, _ in res for k, v in s.items()}, facts={n: f for n, _, f in res})

    def chain_ladders(self, asset, chain, side, against=None):
        """-> {'direct': ladder paid in USDC or USDT, 'via X': ladder paid in another coin}. levels: (price, dollars, pool)
        against: only pools that trade the coin for exactly this one."""
        memo, key = self.memo, (self.when.get("pools"), len(self.ticks) and self.ticks[-1][0], asset, chain, side, against)
        if key not in memo:
            if len(memo) > 4000:
                memo.clear()
            memo[key] = self._chain_ladders(asset, chain, side, against)
        return memo[key]

    def _chain_ladders(self, asset, chain, side, against):
        at = self.pool_time(chain)
        usd = {c: p for c in ({t[0] for t in self.reg["tokens"][chain].values()}) if (p := self.price_at(c, at))}
        st_, tok, fair = self.g("pools").get("state", {}), self.reg["tokens"][chain], self.price_at(asset, at)
        groups = {}
        for p in self.reg["pools"]:
            if p["chain"] != chain:
                continue
            a, s = (tok[p["t0"]][0], tok[p["t1"]][0]), st_.get((p["id"], p["t0"], p["t1"]) if p["kind"] in QUOTED else p["id"])
            if asset not in a or not s or (against and against not in a):
                continue
            l, other, mid = pool_ladder(p, s, tok, asset, side, usd)
            if not l or not mid or not fair or abs(mid / fair - 1) > (0.005 if p["kind"] == "v4hook" else 0.03):
                continue                    # a pool this far off the market is a trap or a dead pool, not a bargain
            sym = tok[p["t0"] if a[0] == asset else p["t1"]][1]
            name = f"{p['dex']} {sym}" if p["kind"] in ("curve", "fluid") else f"{p['dex']} {p['kind']} {sym}" if p["kind"] in QUOTED else f"{p['dex']} {p['kind']} {s['fee'] * 100:.4g}% {sym}"
            groups.setdefault("direct" if other in MAIN or against else "via " + other, []).append((name, l))
        return {k: merge(v, side) for k, v in groups.items()}

    def pool_time(self, chain):
        """The moment a chain's pools were priced: its last block, or our reading time if the chain is lagging."""
        f = self.g("pools").get("facts", {}).get(chain, {})
        at, b = f.get("read_at"), f.get("block_time")
        return at if not b or not at or at - b > 30 else min(at, b + 1)

    def coverage(self, c):
        """How much of what I meant to read I really read: (places read, places tried, names missing)."""
        want = self.asked.get(c, set()) | set(self.g("prices").get("silent", []))        # an exchange that sent no price list was never asked for a book
        got = {v for v, k in self.g("books") if k == c}
        ch = {p["chain"] for p in self.reg["pools"] if c in (self.reg["tokens"][p["chain"]][p["t0"]][0], self.reg["tokens"][p["chain"]][p["t1"]][0])}
        back = {n for n in ch if self.g("pools").get("facts", {}).get(n)}
        return len(got & want) + len(back), len(want) + len(ch), sorted((want - got) | (ch - back))

    # ------------------------------------------------ gas and chain clocks
    def _gas(self):
        def one(n):
            c = self.reg["chains"][n]
            try:
                p = self.price(c["native"])
                return n, gas_usd(Chain(n, c, self.f), p, 90) if p else None
            except Exception as e:
                self._bad("gas", n, e)
                return n, None
        with cf.ThreadPoolExecutor(17) as ex:
            return {n: g for n, g in ex.map(one, self.reg["chains"]) if g}

    # ------------------------------------------------ bridges: every pair, always the same amount
    def _bridges(self):
        ch = {n: next((a for a, t in self.reg["tokens"][n].items() if t[0] == "USDC" and t[2] == 6 and t[1] == "USDC"), None) for n in ("Ethereum", "Base", "Arbitrum", "Optimism", "Unichain", "Ink", "Polygon", "HyperEVM", "Monad", "World Chain", "Linea")}
        prs = [(a, b) for a in ch for b in ch if a != b and ch[a] and ch[b]]

        def one(p):
            a, b = p
            r = self.f.get(src.ACROSS.format(a=ch[a], b=ch[b], x=self.reg["chains"][a]["id"], y=self.reg["chains"][b]["id"]), ttl=1500, max_stale=21600, timeout=8, tries=2)
            try:
                d = r.data
                cap, lp, gas = (float(d[k]["pct"]) / 1e18 for k in ("relayerCapitalFee", "lpFee", "relayerGasFee"))
                return p, dict(bps=(cap + lp) * 1e4, flat=gas * 1e4, seconds=d.get("estimatedFillTimeSec"), instant_max=float(d["limits"]["maxDepositInstant"]) / 1e6)
            except (TypeError, KeyError, ValueError):
                return p, None
        with cf.ThreadPoolExecutor(8) as ex:
            r = {k: v for k, v in ex.map(one, prs) if v}
        if len(r) < len(prs):
            self._bad("bridges", "Across", f"{len(prs) - len(r)} of {len(prs)} routes gave no price")
        return r

    # ------------------------------------------------ hourly price history of the basket
    def _history(self):
        day = int(self.clock() // 86400)
        rows = self.g("prices").get("spots", {})
        coins = [c for c in self.basket() if c not in src.STOCKS or c in ("GOLD", "PAXG")]     # PAXG stands in for gold

        def one(c):
            sym = {"GOLD": "PAXG"}.get(c, rows.get(("Binance spot", c), {}).get("sym", c))
            k = []
            for a, b in ((day - 126, day - 85), (day - 85, day - 44), (day - 44, None)):
                u = f"https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1h&limit=1000&startTime={a * 86400000}" + (f"&endTime={b * 86400000 - 1}" if b else "")
                r = self.f.get(u, ttl=1500 if b is None else 86400 * 2, max_stale=86400 * 3)
                if r.ok:
                    k += [(int(x[0]) // 3600000, float(x[2]), float(x[3]), float(x[4]), float(x[7])) for x in r.data]
            return c, k
        out = {}
        with cf.ThreadPoolExecutor(12) as ex:
            for c, k in ex.map(one, coins):
                if len(k) >= 24 * 31:
                    out[c] = k
                else:
                    self._bad("history", c, f"only {len(k)} hours")
        return out

    # ------------------------------------------------ past funding for the basket, once every few hours
    def _funding_history(self):
        now = int(self.clock() * 1000)
        t0 = (now // 86400000 - 30) * 86400000
        rows = self.g("prices").get("perps", {})
        U = {"Binance": lambda s: f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={s}USDT&startTime={t0}&limit=1000", "Aster": lambda s: f"https://fapi.asterdex.com/fapi/v1/fundingRate?symbol={s}USDT&startTime={t0}&limit=1000",
             "Bybit": lambda s: f"https://api.bybit.com/v5/market/funding/history?category=linear&symbol={s}USDT&limit=200", "dYdX": lambda s: f"https://indexer.dydx.trade/v4/historicalFunding/{s}-USD?limit=720"}

        def one(j):
            v, c, s = j
            r = self.f.get(U[v](s), ttl=20000, max_stale=172800)
            try:
                d = r.data
                if v in ("Binance", "Aster"):
                    x = [(int(y["fundingTime"]), float(y["fundingRate"])) for y in d]
                elif v == "Bybit":
                    x = [(int(y["fundingRateTimestamp"]), float(y["fundingRate"])) for y in d["result"]["list"]]
                else:
                    x = [(int(_iso(y["effectiveAt"]) * 1000), float(y["rate"])) for y in d["historicalFunding"]]
                tot = lambda n: sum(q for t, q in x if t > now - n * 86400000) / n * 36500
                if not x or min(t for t, _ in x) > now - 28 * 86400000:
                    return (v, c), None
                day = {}
                for t, q in x:
                    day[t // 86400000] = day.get(t // 86400000, 0) + q * 36500
                return (v, c), dict(week=tot(7), month=tot(30), daily=dict(sorted(day.items())[1:-1]))
            except (TypeError, KeyError, ValueError):
                return (v, c), None
        jobs = [(v, c, rows[(v, c)]["sym"]) for v in U for c in self.basket() if (v, c) in rows]
        with cf.ThreadPoolExecutor(12) as ex:
            return {k: h for k, h in ex.map(one, jobs) if h}

    # ------------------------------------------------ lending
    def _lending(self):
        with cf.ThreadPoolExecutor(2) as ex:
            y, b = ex.map(lambda k: self.f.get(src.LLAMA[k], ttl=1500, max_stale=21600, timeout=25), ("yields", "borrow"))
        if not y.ok:
            raise ConnectionError(y.error)
        bor = {x["pool"]: x for x in (b.data or [])}
        want = {"USDC": "USDC", "USDT": "USDT", "USDT0": "USDT", "USD₮0": "USDT", "WETH": "ETH", "ETH": "ETH", "WBTC": "BTC", "CBBTC": "BTC", "BTCB": "BTC", "KBTC": "BTC", "WSTETH": "WSTETH", "SOL": "SOL", "WBNB": "BNB", "BNB": "BNB", "LINK": "LINK", "AAVE": "AAVE", "USDS": "USDS", "USDE": "USDE", "WHYPE": "HYPE", "WAVAX": "AVAX", "WPOL": "POL", "UNI": "UNI"}
        out = []
        chains = {c["llama"]: n for n, c in self.reg["chains"].items()} | {"Solana": "Solana"}
        for p in y.data["data"]:
            c, n = want.get(str(p["symbol"]).upper()), chains.get(p["chain"])
            if c and n and p["project"] in src.LENDERS and p["exposure"] == "single" and (p["tvlUsd"] or 0) >= 3e6 and p.get("apyBase") is not None and 0 <= p["apyBase"] < 60 and not p.get("outlier"):
                q = bor.get(p["pool"], {})
                sup, use = src.num(q.get("totalSupplyUsd")), src.num(q.get("totalBorrowUsd"))
                out.append(dict(coin=c, chain=n, where=p["project"], supply=round(p["apyBase"], 2), rewards=round(p.get("apyReward") or 0, 2), usual=round(p["apyMean30d"], 2) if p.get("apyMean30d") is not None else None,
                                borrow=round(q["apyBaseBorrow"], 2) if q.get("apyBaseBorrow") is not None and q.get("borrowable") and not q.get("mintedCoin") else None,      # with a mintedCoin the rate is for another coin
                                main=not p.get("poolMeta") and p["pool"] in bor, in_use=round(use / sup, 2) if sup and use is not None else None, size_usd=round(p["tvlUsd"])))
        return out

    # ------------------------------------------------ can coins get in and out of each exchange
    def _wallets(self):
        def one(kv):
            v, u = kv
            a = self.f.get(u, ttl=1500, max_stale=21600, timeout=25)
            try:
                return v, src.wallets(v, a.data)
            except Exception as e:
                self._bad("wallets", v, a.error or type(e).__name__)
                return v, {}
        with cf.ThreadPoolExecutor(5) as ex:
            return dict(ex.map(one, src.WALLETS.items()))

    # ------------------------------------------------ safety of chains, dollars and venues
    def _safety(self):
        with cf.ThreadPoolExecutor(12) as ex:
            f = {k: ex.submit(self.f.get, src.LLAMA[k], ttl=20000, timeout=25) for k in ("chains", "stables", "hacks")}
            l2 = {n: ex.submit(self.f.get, src.OTHER["l2beat"].format(slug=s), ttl=80000) for n, s in src.L2.items()}
            gp = ex.submit(self.f.get, src.OTHER["growthepie"], ttl=20000, timeout=25)
        out = dict(chains={n: {} for n in self.reg["chains"]}, dollars={}, hacks=[])
        ll = {c["llama"]: n for n, c in self.reg["chains"].items()}

        def locked():
            for x in f["chains"].result().data:
                if x["name"] in ll:
                    out["chains"][ll[x["name"]]]["locked_usd"] = round(x["tvl"])

        def stages():
            for n, r in l2.items():
                d = r.result().data
                if isinstance(d, dict):
                    s = re.fullmatch(r"Stage [0-2]", str(d.get("stage")))
                    out["chains"][n]["stage"] = s.group(0) if s else "not rated"
                    out["chains"][n]["warnings"] = sum(1 for k in d.get("risks") or [] if k.get("sentiment") == "bad")
                else:
                    self._bad("safety", "L2BEAT " + n, r.result().error or "wrong shape")

        def usage():
            gk = {c["growthepie"]: n for n, c in self.reg["chains"].items() if c["growthepie"]}
            name = {"txcosts_median_usd": "usual_fee_usd", "daa": "daily_users", "stables_mcap": "dollars_on_chain", "fees_paid_usd": "fees_per_day_usd", "txcount": "transactions_per_day"}
            last = {}
            for x in gp.result().data:
                if x["origin_key"] in gk and x["metric_key"] in name:
                    k = (gk[x["origin_key"]], name[x["metric_key"]])
                    if k not in last or x["date"] > last[k][0]:
                        last[k] = (x["date"], x["value"])
            for (n, m), (_, v) in last.items():
                out["chains"][n][m] = round(v, 5)

        def dollars():
            for x in f["stables"].result().data["peggedAssets"]:
                s = {"USDC": "USDC", "USDT": "USDT", "USDS": "USDS", "USDe": "USDE", "DAI": "DAI", "PYUSD": "PYUSD", "FDUSD": "FDUSD", "USD1": "USD1", "GHO": "GHO", "crvUSD": "CRVUSD", "RLUSD": "RLUSD"}.get(x["symbol"])
                now, wk, mo = ((x.get(k) or {}).get("peggedUSD") or 0 for k in ("circulating", "circulatingPrevWeek", "circulatingPrevMonth"))
                if s and now > 1e8 and s not in out["dollars"]:
                    out["dollars"][s] = dict(price=round(x["price"], 5) if src.num(x.get("price")) else None, supply_usd=round(now), week=round(now / wk - 1, 4) if wk else None, month=round(now / mo - 1, 4) if mo else None)

        def hacks():
            names = ("aave", "compound", "morpho", "spark", "fluid", "uniswap", "aerodrome", "pancakeswap", "sushi", "across", "hyperliquid", "lighter", "aster", "paradex", "dydx", "extended", "pacifica", "orderly", "backpack", "bybit", "binance", "okx", "kucoin", "gate", "bitget", "mexc", "kraken", "coinbase", "venus", "maple", "ethena", "lido")
            for x in f["hacks"].result().data:
                if (x.get("date") or 0) > self.clock() - 365 * 86400:
                    hit = next((n for n in names if re.search(rf"\b{n}\b", str(x.get("name")).lower())), None)
                    out["hacks"].append(dict(day=time.strftime("%Y-%m-%d", time.gmtime(x["date"])), venue=hit, chains=[] if x.get("targetType") == "CEX" else [ll[c] for c in (x.get("chain") or []) if c in ll], usd=round(x.get("amount") or 0), bridge=bool(x.get("bridgeHack"))))
        for name, part in (("DefiLlama chains", locked), ("L2BEAT", stages), ("growthepie", usage), ("stablecoins", dollars), ("hacks", hacks)):
            try:                                # one bad feed must not hide the others
                part()
            except Exception as e:
                self._bad("safety", name, type(e).__name__)
        return out

    # ------------------------------------------------ mood and background numbers
    def _context(self):
        now = self.clock()
        fill = dict(start=time.strftime("%Y-%m-%d", time.gmtime(now - 38 * 86400)), h1=int(now // 3600 * 3600000), h0=int(now // 3600 * 3600000 - 40 * 86400000))
        keys = ["fear_greed", "onchain", "dvol_btc", "dvol_eth", "options_btc", "options_eth", "sofr", "fx", "vix", "global", "caps", "solana_pools", "solana_prices", "solana_health"]

        def one(k):
            u = src.OTHER[k]
            if isinstance(u, tuple):
                return k, self.f.get(u[0], u[1], ttl=600, max_stale=7200)
            return k, self.f.get(u.format(**fill) if "{" in u else u, ttl=3000, max_stale=172800, text=k == "vix")
        with cf.ThreadPoolExecutor(14) as ex:
            r = dict(ex.map(one, keys))
        o, D = {}, {k: v.data for k, v in r.items()}
        for k, v in r.items():
            if not v.ok:
                self._bad("context", k, v.error)

        def part(name, fn):
            try:
                o[name] = fn()
            except Exception as e:
                self._bad("context", name, type(e).__name__)
        part("fear_and_greed", lambda: dict(now=int(D["fear_greed"]["data"][0]["value"]), week_ago=int(D["fear_greed"]["data"][7]["value"]), month_ago=int(D["fear_greed"]["data"][30]["value"])))
        part("overnight_dollar_rate", lambda: float(D["sofr"]["refRates"][0]["percentRate"]))
        part("euro_in_dollars", lambda: round(1 / float(D["fx"]["rates"]["EUR"]), 4))
        part("stock_fear_vix", lambda: float(D["vix"].strip().splitlines()[-1].split(",")[4]))
        part("crypto_market", lambda: dict(total_usd=round(D["global"]["data"]["total_market_cap"]["usd"]), btc_share=round(D["global"]["data"]["market_cap_percentage"]["btc"], 1), eth_share=round(D["global"]["data"]["market_cap_percentage"]["eth"], 1), day_change=round(D["global"]["data"]["market_cap_change_percentage_24h_usd"], 2)))
        part("market_caps", lambda: {c: round(x["market_cap"]) for x in reversed(D["caps"]) if (c := src.coin(x["symbol"])[0]) and x["market_cap"]})
        for c in ("btc", "eth"):
            def oc(c=c):
                rows = [x for x in D["onchain"]["data"] if x["asset"] == c and x.get("CapMVRVCur")]
                t, w = rows[-1], [x for x in rows if x.get("FlowInExUSD")][-7:]
                return dict(day=str(t["time"])[:10], price_vs_holders_cost=round(float(t["CapMVRVCur"]), 2), active_addresses=int(float(t["AdrActCnt"])), week_net_into_exchanges_usd=round(sum(float(x["FlowInExUSD"]) - float(x["FlowOutExUSD"]) for x in w)))
            part("onchain_" + c, oc)
            part("options_" + c, lambda c=c: self._options(D["options_" + c], D["dvol_" + c]))
        part("solana", lambda: dict(prices={src.SOL_MINTS[k]: dict(price=round(v["usdPrice"], 6), pool_dollars=round(v.get("liquidity") or 0)) for k, v in D["solana_prices"].items() if k in src.SOL_MINTS},
                                    sol_pools=len(D["solana_pools"]), sol_pool_dollars=round(sum((x.get("liquidity") or {}).get("usd") or 0 for x in D["solana_pools"])), sol_day_volume=round(sum((x.get("volume") or {}).get("h24") or 0 for x in D["solana_pools"])),
                                    transactions_per_second=round(sum(x["numNonVoteTransactions"] for x in D["solana_health"]["result"]) / sum(x["samplePeriodSecs"] for x in D["solana_health"]["result"]))))
        return o

    def _options(self, chain, dvol):
        """What option buyers expect: yearly swings by date, and how much more they pay for crash cover than for upside."""
        now, by = self.clock(), {}
        for x in chain["result"]:
            m = re.fullmatch(r"[A-Z]+-(\d{1,2}[A-Z]{3}\d{2})-(\d+)-([CP])", x["instrument_name"])
            if m and x.get("mark_iv") and x.get("underlying_price"):
                t = time.mktime(time.strptime(m.group(1), "%d%b%y")) - time.timezone + 8 * 3600
                if t > now + 43200:
                    by.setdefault(t, []).append((float(m.group(2)) / x["underlying_price"], m.group(3), x["mark_iv"], x["open_interest"] * x["underlying_price"]))
        term = []
        for t, v in sorted(by.items()):
            days, iv = (t - now) / 86400, lambda k, cp: min((abs(a - k), z) for a, b, z, _ in v if b == cp)[1]
            atm = (iv(1, "C") + iv(1, "P")) / 2
            w = atm / 100 * math.sqrt(days / 365)
            term.append(dict(days=round(days, 1), swings=round(atm, 1), crash_cover_premium=round(iv(math.exp(-w), "P") - iv(math.exp(w), "C"), 1), open_usd=round(sum(z for *_, z in v))))
        keep = [min(term, key=lambda x: abs(x["days"] - d)) for d in (2, 7, 30, 90, 180)]
        d = dvol["result"]["data"]
        return dict(index_now=d[-1][4], index_month_range=[min(x[3] for x in d[-720:]), max(x[2] for x in d[-720:])], by_date=[k for i, k in enumerate(keep) if k not in keep[:i]])

    # ------------------------------------------------ live router quotes: ONLY when the caller said live=true
    def router_quote(self, chain, c, side, usd):
        """What a real router offers for this exact trade right now, in bps against the fair price. The router sees the coin and the size."""
        T, fair = self.reg["tokens"][chain], self.price(c)
        dollar = next((a for a, t in T.items() if t[0] == "USDC" and t[1] == "USDC"), None) or next((a for a, t in T.items() if t[0] == "USDT"), None)
        in_pools = [t for p in self.reg["pools"] if p["chain"] == chain for t in (p["t0"], p["t1"]) if T[t][0] == c and int(t, 16)]
        coin_ = max(set(in_pools), key=in_pools.count) if in_pools else None
        if not dollar or not coin_ or chain not in src.KYBER:
            return None
        a, b = (dollar, coin_) if side == "buy" else (coin_, dollar)
        amount = int((usd if side == "buy" else usd / fair) * 10 ** T[a][2])
        best = None
        ways = [(f"https://aggregator-api.kyberswap.com/{src.KYBER[chain]}/api/v1/routes?tokenIn={a}&tokenOut={b}&amountIn={amount}", lambda d: d["data"]["routeSummary"]["amountOut"])]
        if chain in src.PARA:
            ways.append((f"https://api.paraswap.io/prices?srcToken={a}&destToken={b}&amount={amount}&srcDecimals={T[a][2]}&destDecimals={T[b][2]}&network={self.reg['chains'][chain]['id']}&side=SELL", lambda d: d["priceRoute"]["destAmount"]))
        for u, read in ways:
            r = self.f.get(u, ttl=5, max_stale=5, tries=1, timeout=8)
            try:
                out = int(read(r.data)) / 10 ** T[b][2]
            except (TypeError, KeyError, ValueError):
                continue
            q = self.price_at(c, r.at)
            k = (usd / out / q - 1) * 1e4 if side == "buy" else (1 - out / (usd / fair) / q) * 1e4
            if -100 < k < 5000 and (best is None or k < best):
                best = k                        # better than the market by over 1% is a mistake, not a gift
        return best

    # ------------------------------------------------ QWAP on the QMS testnet
    def _qwap(self):
        ch = Chain("QMS testnet", dict(rpc=[QMS_RPC], opstack=False), self.f)
        n = int(ch.multi([(QWAP_FACTORY, sel("allPairsLength()"))], 600)[0], 16)
        n = min(n, 2000)
        ids = [addr(int(h, 16)) for h in ch.multi([(QWAP_FACTORY, sel("allPairs(uint256)") + word(i)) for i in range(n)], 600) if h]
        r = ch.multi([(p, s) for p in ids for s in (sel("token0()"), sel("token1()"), sel("getReserves()"))] + [(MULTICALL3, sel("getCurrentBlockTimestamp()")), (MULTICALL3, sel("getBlockNumber()"))], 5)
        toks = sorted({addr(int(h, 16)) for i, h in enumerate(r[:-2]) if i % 3 < 2 and h})
        m = ch.multi([(t, s) for t in toks for s in (sel("decimals()"), sel("symbol()"))], 3600)
        known = self.reg.get("qms", {})
        info = {}
        for i, t in enumerate(toks):
            d = _w(m[2 * i], 0)
            info[t] = (known.get(t), d if d is not None and d <= 36 else None)
        pools = []
        for i, p in enumerate(ids):
            a, b, h = r[3 * i:3 * i + 3]
            if not (a and b and h):
                continue
            a, b = addr(int(a, 16)), addr(int(b, 16))
            if info[a][1] is None or info[b][1] is None:
                continue
            pools.append(dict(id=p, t0=a, t1=b, s0=info[a][0], s1=info[b][0], x=_w(h, 0) / 10 ** info[a][1], y=_w(h, 1) / 10 ** info[b][1]))
        return dict(pools=pools, count=n, block_time=_w(r[-2], 0), block=_w(r[-1], 0), fee=0.003, dec={p: (info[addr(int(r[3 * i], 16))][1], info[addr(int(r[3 * i + 1], 16))][1]) for i, p in enumerate(ids) if all(r[3 * i:3 * i + 3])})

    def _qwap_flow(self, hour=360, step=60):
        """Trades of the last hour in the pools of known coins. A block is ten seconds. Only blocks not read before are asked for."""
        q = self.g("qwap")
        if not q.get("block"):
            return {}
        known = [p for p in q["pools"] if p["s0"] and p["s1"]]
        ch, top = Chain("QMS testnet", dict(rpc=[QMS_RPC], opstack=False), self.f), q["block"]
        old = self.g("qwap_flow")
        done = old["to"] if old.get("to") and old["to"] > top - hour and old["whole"] else top - hour
        todo = [(a, min(a + step - 1, top)) for a in range(done + 1, top + 1, step)]

        def one(r):
            a = self.f.get(QMS_RPC, {"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": [{"fromBlock": hex(r[0]), "toBlock": hex(r[1]), "address": [p["id"] for p in known], "topics": [SWAP]}]}, ttl=0, max_stale=0, timeout=25, keep=False, check=lambda d: isinstance(d, dict) and isinstance(d.get("result"), list))
            return a.data["result"] if a.ok else None
        with cf.ThreadPoolExecutor(4) as ex:
            got = list(ex.map(one, todo))
        if done == top - hour:
            self.swaps.clear()
        for l in (l for g in got if g for l in g):
            v, d = [_w(l["data"][2:], i) for i in range(4)], q["dec"].get(l["address"].lower())
            if d and None not in v and len(l["topics"]) == 3:
                self.swaps.append((int(l["blockNumber"], 16), l["address"].lower(), v[0] / 10 ** d[0], v[1] / 10 ** d[1], v[2] / 10 ** d[0], v[3] / 10 ** d[1], "0x" + l["topics"][2][-40:]))
        while self.swaps and self.swaps[0][0] <= top - hour:
            self.swaps.popleft()
        whole = all(g is not None for g in got)
        if not whole:
            self._bad("qwap_flow", "QWAP trades", f"{sum(g is None for g in got)} of {len(got)} parts of the last hour did not come")
        return dict(to=top, swaps=list(self.swaps), whole=whole)


def _iso(s):
    import calendar
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
