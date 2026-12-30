"""The questions this tool answers. Each answer says what it found, how it worked it out, how old the data is and what it could not check."""
import math, statistics as st, time
from . import __version__, sources as src
from .ladder import cost_bps, max_size, split, walk
from .explore import Explore
from .market import Market, load, median
from .models import FUND, MIX, RISK, SIGNALS, Risk, funding_guess, patient_cost_bps, wipeout_distance
from .pools import MAIN, STABLE

ROUTER = load("router_check.json")
_p = FUND["pairs_test"]["tool says it pays"]
HAIRCUT = _p["real_bps"] / _p["expected_bps"]          # what past gap calls really earned, as a share of the forecast
SIDES = ("buy", "sell", "long", "short")
OWN_KEYS = src.ONCHAIN


class Ask(ValueError):
    """The question needs fixing. The message says how."""


def r(x, n=2):
    return None if x is None else round(x, n)


def sig(x, n=4):
    return None if x is None else float(f"{x:.{n}g}")


class Answers(Explore):
    def __init__(self, market=None, diary=None):
        self.m, self.d = market or Market(), diary

    # ---------------------------------------------------------------- shared checks
    def _coin(self, asset, live=False, dollars=False):
        c, _ = src.coin(str(asset or ""))
        c = {"WETH": "ETH", "BITCOIN": "BTC", "ETHEREUM": "ETH", "ETHER": "ETH", "SOLANA": "SOL", "CBBTC": "BTC", "SPX": "SP500", "SPY": "SP500", "US500": "SP500", "TESLA": "TSLA", "NVIDIA": "NVDA", "DOGECOIN": "DOGE", "RIPPLE": "XRP", "CHAINLINK": "LINK", "HYPERLIQUID": "HYPE", "USDT0": "USDT", "TETHER": "USDT", "USD": "USDC", "SUSD": None}.get(c, c) if c else None
        if not c or c not in self.m.g("prices").get("fair", {}):
            raise Ask(f"I don't have a price for that coin. I cover {len(self.m.g('prices').get('fair', {}))} tickers; use the plain ticker, for example ETH.")
        if c in STABLE and not dollars:
            raise Ask(f"{c} is a dollar coin, so there is no position to take. To change one coin into another ask 'swap', or 'rates' to earn on it.")
        if live and c not in self.m.basket():
            self.m.extra.add(c)
        return c

    def _chain(self, name):
        k = lambda x: str(x).lower().replace(" ", "").replace("mainnet", "").replace("bsc", "bnbchain")
        n = next((n for n in self.m.reg["chains"] if k(n) == k(name) or k(n) == k(name) + "chain"), None)
        if not n:
            raise Ask("The chain must be one of: " + ", ".join(self.m.reg["chains"]) + ".")
        return n

    @staticmethod
    def _num(x, name, lo, hi, default=None):
        if x is None:
            if default is None:
                raise Ask(f"Please give {name}.")
            return float(default)
        try:
            v = float(x)
        except (TypeError, ValueError):
            raise Ask(f"{name} must be a number.") from None
        if not (lo <= v <= hi):
            raise Ask(f"{name} must be between {lo:g} and {hi:g}.")
        return v

    def _frame(self, *groups):
        """The part every answer ends with."""
        prob = [p for g in groups for p in self.m.problems.get(g, [])]
        return dict(data_age_seconds={g: self.m.age(g) for g in groups}, could_not_read=prob[:8] + ([f"and {len(prob) - 8} more"] if len(prob) > 8 else []))

    def _complete(self, c, out):
        """Say it up front when too much of the market is missing for the answer to be trusted."""
        got, tried, missing = self.m.coverage(c)
        out["places_read"] = f"{got} of {tried}"
        if missing:
            out["places_missing"] = missing[:12]
        out["complete"] = tried > 0 and got >= 0.75 * tried
        if not out["complete"]:
            out["answer"] = f"INCOMPLETE: I could only read {got} of {tried} places, so a better one may be missing. Ask again in a minute. " + out["answer"]
        return out

    READS = dict(where="futures spot", size="futures spot", arbitrage="futures spot", coin="futures spot", markets="futures", history="futures", depth="futures", swap="spot")

    def name_gaps(self, name, args, out):
        """Name the exchanges that sent nothing, next to the answer: one that is blocked here must never just vanish from the list."""
        only, part, read = args.get("where") or args.get("only"), [str(x).lower() for x in args.get("venues") or [""]], {"depth": src.BOOKS, "history": src.CANDLES}.get(name)
        use = "spot" if args.get("side") in ("buy", "sell") else self.READS.get(name, "")

        def counts(v):
            """Would this place have been part of the answer?"""
            if v not in src.PERP and v not in src.SPOT:
                return only not in ("futures", "exchange")          # a chain
            own = v in src.ONCHAIN
            return ("spot" if v in src.SPOT else "futures") in use and any(x in v.lower() for x in part) and (read is None or v in read) and {
                "on_chain": own, "own_keys": own, "exchange": not own, "futures": v in src.PERP, "chain": False}.get(only, True)
        gone = [v for v in dict.fromkeys([*self.m.g("prices").get("silent", []), *out.get("places_missing", [])]) if name in self.READS and counts(v)]
        if gone:
            out["not_read"] = gone
            out["warnings"] = [*(out.get("warnings") or []), f"could not read {', '.join(gone[:8])}{' and others' if len(gone) > 8 else ''} from this machine, so this answer leaves {'them' if len(gone) > 1 else 'it'} out"]
        return out

    def risk_model(self):
        self.m.need("history")
        return Risk(self.m.g("history"), self.m.clock())

    def _median_funding(self, c, week=False):
        if week:
            v = [h["week"] for (vn, k), h in self.m.g("funding_history").items() if k == c]
        else:
            v = [x["funding"] for (vn, k), x in self.m.g("prices")["perps"].items() if k == c and (x["vol"] or 0) > 1e5]
        return median(v)

    def _hold(self, v, c, days):
        x = self.m.g("prices")["perps"][(v, c)]
        h, mw = self.m.g("funding_history").get((v, c)), self._median_funding(c, True)
        g = funding_guess(x["funding"], self._median_funding(c) if self._median_funding(c) is not None else x["funding"], days, h, mw)
        return (*g, "past and present rates" if h and mw is not None else "present rates only")

    # ---------------------------------------------------------------- places to trade
    def _futures(self, c, side, usd, days):
        """Every futures market for this coin with the full cost of getting in, holding and getting out."""
        out = []
        buy, sell = ("buy", "sell") if side == "long" else ("sell", "buy")
        books = self.m.every_book()
        for (v, k), x in self.m.g("prices")["perps"].items():
            if k != c:
                continue
            fee = x["fee"] if x["fee"] is not None else src.FEES[v][0]
            b = books.get((v, c))
            ein = cost_bps(b[buy], usd, b["mid"], buy) if b else None
            eout = cost_bps(b[sell], usd, b["mid"], sell) if b else None
            if b and (ein is None or eout is None):
                out.append(dict(place=v, kind="futures", skip="order book too thin for this size"))
                continue
            if not b:
                spread = (x["ask"] / x["bid"] - 1) * 5e3 if x["bid"] and x["ask"] and x["ask"] >= x["bid"] else None
                ein = eout = fee + (spread or 0)
            g, lo, hi, how = self._hold(v, c, days)
            s = 1 if side == "long" else -1
            hold = s * g / 100 * days / 365 * 1e4
            band = sorted(s * z / 100 * days / 365 * 1e4 for z in (lo, hi))
            out.append(dict(place=v, kind="futures", total_bps=ein + eout + hold, get_in=ein, get_out=eout, hold=hold, hold_range=band, gas_usd=0.0, funding_now=x["funding"], funding_expected=g, how=how, checked=bool(b), own_keys=v in OWN_KEYS,
                            day_volume=x["vol"], open_interest=x["oi"], limit_price=walk(b[buy], usd)[2] if b else None, fee=fee, fee_read=src.FEES[v][1] or x["fee"] is not None, premium=(x["mark"] / self.m.price(c) - 1) * 1e4))
        return out

    def _chain_ladder(self, c, n, side, usd):
        """All pools on one chain as one ladder. Pools paid in another coin (ETH, say) also carry the cost of getting that coin first."""
        out = []
        for name, lad in self.m.chain_ladders(c, n, side).items():
            f = 1.0
            if name != "direct":
                h = self._chain_leg(name[4:], n, side, usd)
                if h is None:
                    continue
                f = 1 + h / 1e4 if side == "buy" else 1 - h / 1e4
            out += [(p * f, d * (f if side == "buy" else 1), (q, name)) for p, d, q in lad]
        out.sort(key=lambda x: x[0], reverse=side != "buy")
        return out

    def _chain_cost(self, c, n, side, usd):
        """Cheapest way to do this trade on one chain. -> (cost against fair price in bps, swaps needed, pools used, route, last price) or None"""
        lad = self._chain_ladder(c, n, side, usd)
        flat = [(p, d) for p, d, _ in lad]
        k = cost_bps(flat, usd, self.m.price_at(c, self.m.pool_time(n)), side) if lad else None
        if k is None:
            return None
        use = split(lad, usd)
        big = {p: q for p, q in use.items() if q > usd * 0.03} or use
        ways = sorted({w for _, w in big}, key=lambda w: (w != "direct", w))
        return k, len(big) + sum(w != "direct" for w in ways), {p: round(q) for (p, _), q in big.items()}, " + ".join(ways), walk(flat, usd)[2]

    def _chain_leg(self, x, n, side, usd):
        lad = self.m.chain_ladders(x, n, side).get("direct")
        return cost_bps([(p, d) for p, d, _ in lad], usd, self.m.price_at(x, self.m.pool_time(n)), side) if lad else None

    def _spot(self, c, side, usd, sources=("exchange", "chain")):
        """Every place to buy or sell the coin itself. side: buy or sell. Costs are against the fair price."""
        out = []
        if "exchange" in sources:
            for (v, k), b in self.m.g("books").items():
                if k == c and v.endswith(" spot"):
                    x = cost_bps(b[side], usd, self.m.price_at(c, b["at"]), side)
                    row = self.m.g("prices")["spots"][(v, c)]
                    out.append(dict(place=v, kind="spot exchange", bps=x, fee=b["fee"], fee_read=src.FEES[v][1], gas_usd=0.0, day_volume=row["vol"], limit_price=walk(b[side], usd)[2]) if x is not None else dict(place=v, kind="spot exchange", skip="order book too thin for this size"))
        if "chain" in sources:
            for n in self.m.reg["chains"]:
                k = self._chain_cost(c, n, side, usd)
                g = self.m.g("gas").get(n)
                if k is None:
                    if self.m.chain_ladders(c, n, side):
                        out.append(dict(place=n, kind="on-chain", skip="pools too thin for this size"))
                    continue
                gas = (g or {}).get("swap_usd", 0.0) * (0.4 + 0.6 * k[1])
                out.append(dict(place=n, kind="on-chain", bps=k[0], gas_usd=gas, gas_known=bool(g), route=k[3], limit_price=k[4], pools=k[2]))
        return out

    def _bridge(self, a, b, usd):
        """Moving dollars between two chains. -> (cost in dollars, seconds, note)"""
        if not a or a == b:
            return 0.0, 0, None
        x = self.m.g("bridges").get((a, b))
        if not x:
            return usd * 0.001 + 1, None, "no price for this bridge route, so I assumed 0.1% plus $1"
        note = "bigger than the bridge fills instantly, so expect a wait" if usd > x["instant_max"] else None
        return usd * x["bps"] / 1e4 + x["flat"], x["seconds"], note

    # ---------------------------------------------------------------- 1. where
    def where(self, asset, side="long", usd=1000, days=7, leverage=1, funds_on=None, only=None, live=False, chains=None, top=6):
        side = str(side).lower()
        if side not in SIDES:
            raise Ask("side must be buy, sell, long or short.")
        usd, days, lev = self._num(usd, "usd", 10, 5e7), self._num(days, "days", 0.04, 365, 7), self._num(leverage, "leverage", 1, 200, 1)
        if only not in (None, "futures", "exchange", "chain", "own_keys"):
            raise Ask("only must be futures, exchange, chain or own_keys.")
        if funds_on is not None:
            funds_on = self._chain(funds_on)
        chains = [self._chain(x) for x in chains] if chains else None
        self.m.need("prices")
        c = self._coin(asset, live)
        self.m.need("books", "pools", "gas", "bridges", "history", "funding_history", "safety", "wallets", *(["stock_books"] if c in src.STOCK_SET else []))
        fair, rows, trade = self.m.price(c), [], side in ("long", "short")
        if trade and only in (None, "futures", "own_keys"):
            rows += self._futures(c, side, usd, days)
        if side != "short" and only != "futures" and lev == 1:
            kinds = {"exchange": ("exchange",), "chain": ("chain",), "own_keys": ("chain",)}.get(only, ("exchange", "chain"))
            a = {x["place"]: x for x in self._spot(c, "sell" if side == "sell" else "buy", usd, kinds)}
            b = {x["place"]: x for x in self._spot(c, "sell", usd, kinds)} if side == "long" else {}
            for p, x in a.items():
                y = b.get(p, {})
                if "skip" in x or "skip" in y:
                    rows.append(dict(place=p, kind=x["kind"], skip=x.get("skip") or y.get("skip")))
                    continue
                gas = x["gas_usd"] + y.get("gas_usd", 0)
                rows.append({**x, "get_in": x["bps"], "get_out": y.get("bps", 0.0) if side == "long" else 0.0, "hold": 0.0, "gas_usd": gas, "checked": True, "own_keys": x["kind"] == "on-chain", "total_bps": x["bps"] + (y.get("bps", 0.0) if side == "long" else 0) + gas / usd * 1e4})
        if only == "own_keys":
            rows = [x for x in rows if x.get("own_keys")]
        if chains:                              # the caller named chains: leave the other chains out
            rows = [x for x in rows if x["kind"] != "on-chain" or x["place"] in chains]
        good, thin = [x for x in rows if "skip" not in x], [x["place"] for x in rows if "skip" in x]
        if not good:
            raise Ask(f"Nowhere I check can take ${usd:,.0f} of {c} that way. Try a smaller size" + ("." if c in self.m.basket() else f", or live=true so I may ask the exchanges about {c} directly (they will see that you asked)."))
        if live:
            self._live(good, c, side, usd)
        for x in good:
            if x["kind"] == "on-chain" and funds_on:
                cost, secs, note = self._bridge(funds_on, x["place"], usd)
                x["bridge_usd"], x["bridge_seconds"], x["bridge_note"] = cost, secs, note
                x["total_bps"] += cost / usd * 1e4
        for x in good:                          # a quiet market can show a nice book and still not let you out
            x["quiet"] = bool(x["kind"] != "on-chain" and usd > 0.05 * (x.get("day_volume") or 0))
        good.sort(key=lambda x: (not x["checked"], x["quiet"], x["total_bps"]))
        best = good[0]
        cost = best["total_bps"] * usd / 1e4
        size_warn = None
        if best.get("day_volume") and usd > 0.01 * best["day_volume"]:
            size_warn = f"this is {usd / best['day_volume']:.1%} of a day's volume there"
        near = [x["place"] for x in good[1:6] if x["checked"] and not x["quiet"] and x["total_bps"] - best["total_bps"] < 1.0]
        default = next((x for x in good if x["place"] == ("Binance" if trade else "Binance spot")), None) or next((x for x in good if x["place"] in ("Base", "Ethereum")), None)
        verb = {"buy": "Buy", "sell": "Sell", "long": "Go long", "short": "Go short"}[side]
        about = "you'd be paid about" if cost < 0 else "all-in cost about"
        text = f"{verb} {c} on {best['place']}: {about} ${abs(cost):,.2f} on ${usd:,.0f} ({abs(best['total_bps']) / 100:.3f}%)" + (f" for {days:g} days, in and out." if trade else ".")
        if near:
            text += f" {', '.join(near)} {'is' if len(near) == 1 else 'are'} within 0.01%, so pick on trust or convenience."
        out = dict(answer=text, fair_price=sig(fair, 7), best=self._row(best, usd), others=[self._row(x, usd) for x in good[1:max(1, int(top))]], worst=dict(place=good[-1]["place"], cost_usd=r(good[-1]["total_bps"] * usd / 1e4)), places_compared=len(good), too_thin=thin)
        if default and default is not best:
            out["against_default"] = dict(default=default["place"], saves_usd=r((default["total_bps"] - best["total_bps"]) * usd / 1e4))
        if lev > 1 or side in ("long", "short"):
            R = self.risk_model()
            if R.swing(c, days):
                d = dict(normal_move=r(R.swing(c, days), 4), one_in_twenty_move_against_you=r(R.dip(c, side, days), 4))
                if lev > 1:
                    d.update(leverage=lev, wiped_out_if_price_moves=r(wipeout_distance(lev), 4), chance_of_wipeout=r(R.touch(c, side, wipeout_distance(lev), days), 3))
                    if d["chance_of_wipeout"] > 0.1:
                        out["answer"] += f" But at {lev:g}x there is about a {d['chance_of_wipeout']:.0%} chance of being closed out within {days:g} days."
                out["risk"] = d
        out["warnings"] = [w for w in (size_warn, *self._place_warnings(best), self._wallet_note(best["place"], c, usd / fair) if not trade else None) if w]
        if not live and any(x["kind"] == "on-chain" for x in good):
            e = ROUTER["my_cost_is_higher_by_bps"]
            edge = e["1000"] if usd < 5000 else e["25000"]
            out["on_chain_is_an_upper_limit"] = f"In {ROUTER['trades']} sample trades, real routers beat my on-chain cost by about {e['1000']:g} bps at $1,000 and {e['25000']:g} at $25,000, because they also reach private dealers. live=true asks two routers about the four cheapest chains, but they see the coin and size."
            y = next((x for x in good if x["kind"] == "on-chain"), None)
            if y and y is not best and best["kind"] != "on-chain" and y["total_bps"] - best["total_bps"] < edge * (2 if side == "long" else 1):
                out["answer"] += f" A router on {y['place']} may do better; live=true would check."
        out["how"] = "cost = getting in + getting out (fees, spread and depth at your size, from live books and pools)" + (" + expected holding cost + gas" if trade else " + gas") + (" + bridge" if funds_on else "") + ". Not included: withdrawal fees from exchanges, taxes, discounts you may have."
        t = FUND["rule_test"]["cost_bps_and_rule_saving"]
        out["tested"] = f"Futures choice, {FUND['rule_test']['decisions']} past weekly decisions it was not fitted on: this rule cost {t['rule+history'][0]:.1f} bps a week, always Binance {t['Binance'][0]:.1f}, always Hyperliquid {t['Hyperliquid'][0]:.1f}. That test used fees and funding only, not order book depth." if trade else "Pool maths checked against Uniswap's own quote contract: median difference under 0.1 bps."
        if days > 30 and trade:
            out["warnings"].append("holding cost beyond 30 days was not tested")
        out.update(self._frame("prices", "books", "pools", "gas"))
        self._complete(c, out)
        if out["complete"] and trade and self.d and best["kind"] == "futures" and default and default["kind"] == "futures" and default is not best:
            self.d.say("where", c, side, usd, days, best["place"], default["place"], dict(pick_trade_bps=best["get_in"] + best["get_out"], other_trade_bps=default["get_in"] + default["get_out"], expected_saving=default["total_bps"] - best["total_bps"]), at=self.m.clock())
        return out

    def _live(self, rows, c, side, usd):
        """Ask real routers about the four cheapest chains. They see the coin and the size, so only on request."""
        import concurrent.futures as cf
        top = sorted((x for x in rows if x["kind"] == "on-chain"), key=lambda x: x["total_bps"])[:4]
        self.m._tick()
        legs = [(x, k, w) for x in top for k, w in ([("get_in", "sell" if side == "sell" else "buy")] + ([("get_out", "sell")] if side == "long" else []))]
        with cf.ThreadPoolExecutor(8) as ex:
            got = list(ex.map(lambda z: self.m.router_quote(z[0]["place"], c, z[2], usd), legs))
        for (x, k, _), q in zip(legs, got):
            if q is not None and q < x[k]:
                x["total_bps"] += q - x[k]
                x[k] = q
                x["live_quote"] = True

    def _row(self, x, usd):
        o = dict(place=x["place"], kind=x["kind"], cost_usd=r(x["total_bps"] * usd / 1e4), cost_bps=r(x["total_bps"], 1), in_bps=r(x["get_in"], 1), out_bps=r(x["get_out"], 1))
        if x["kind"] == "futures":
            o.update(hold_bps=r(x["hold"], 1), hold_bps_range=[r(z, 1) for z in x["hold_range"]], funding_now_pct_year=r(x["funding_now"], 1), funding_expected_pct_year=r(x["funding_expected"], 1), guess_uses=x["how"])
        if x["kind"] == "on-chain":
            o.update(gas_usd=sig(x["gas_usd"], 3), **(dict(route="live router quote") if x.get("live_quote") else dict(route=x["route"], pools=x["pools"])))
            for k in ("bridge_usd", "bridge_seconds", "bridge_note"):
                if x.get(k) is not None:
                    o[k] = r(x[k], 3) if k != "bridge_note" else x[k]
        if x.get("limit_price"):
            o["last_price_touched_with_fees"] = sig(x["limit_price"], 7)
        if x.get("quiet"):
            o["quiet_market"] = "your size is over 5% of a day's volume here, so it is ranked below busier places"
        o["you_hold_the_keys"] = bool(x.get("own_keys"))
        if not x["checked"]:
            o["note"] = "order book not checked, so the real cost at this size may be higher"
        if x.get("fee_read") is False:
            o["fee_note"] = f"assumes a {x['fee'] / 100:g}% fee I could not confirm on the venue's own page"
        return o

    def _wallet_note(self, place, c, coins):
        w = self.m.g("wallets").get(place, {}).get(c)
        if not w:
            return None
        if not w[1]:
            return f"{place} has closed {c} withdrawals right now: you could trade it there but not take it out"
        return f"taking it out of {place} costs at least {w[2]:g} {c} (${w[2] * self.m.price(c):,.2f}), not counted above" if w[2] and w[2] > coins * 1e-4 else None

    def _stuck(self, buy, sell, c):
        """Why a price gap may not be takeable: coins can't leave the cheap place or enter the dear one."""
        a, b = self.m.g("wallets").get(buy, {}).get(c), self.m.g("wallets").get(sell, {}).get(c)
        return f"{buy} has closed {c} withdrawals" if a and not a[1] else f"{sell} has closed {c} deposits" if b and not b[0] else None

    def _place_warnings(self, x):
        s, out = self.m.g("safety"), []
        c = s.get("chains", {}).get(x["place"], {})
        if c.get("stage") in ("Stage 0", "not rated"):
            out.append(f"{x['place']} is {c['stage']} on L2BEAT: its operators can still override the safety system")
        if x["place"] == "Paradex":
            out.append("Paradex charges bots using its API 0.02%; people using its website pay nothing")
        n = x["place"].lower().split()[0]
        h = [k for k in s.get("hacks", []) if k["venue"] == n]
        if h:
            out.append(f"{x['place']} appears in the hack list in the last year (${sum(k['usd'] for k in h):,.0f}, latest {max(k['day'] for k in h)})")
        return out

    # ---------------------------------------------------------------- 2. how big
    def size(self, asset, side="buy", max_cost_pct=0.1, days=7, account_usd=None, risk_pct=2, usd=None, live=False, chains=None, top=8):
        side = str(side).lower()
        if side not in SIDES:
            raise Ask("side must be buy, sell, long or short.")
        lim = self._num(max_cost_pct, "max_cost_pct", 0.001, 10, 0.1) * 100
        days, risk = self._num(days, "days", 0.04, 365, 7), self._num(risk_pct, "risk_pct", 0.01, 100, 2)
        acct = self._num(account_usd, "account_usd", 10, 1e10) if account_usd is not None else None
        usd = self._num(usd, "usd", 1, 1e9) if usd is not None else None
        chains = [self._chain(x) for x in chains] if chains else None
        self.m.need("prices")
        c = self._coin(asset, live)
        self.m.need("books", "pools", "gas", "history", *(["stock_books"] if c in src.STOCK_SET else []))
        way, fair, rows = "buy" if side in ("buy", "long") else "sell", self.m.price(c), []
        for (v, k), b in self.m.every_book().items():
            if k != c:
                continue
            spot = v.endswith(" spot")
            if (spot and side == "short") or (not spot and side in ("buy", "sell")):
                continue
            x = self.m.g("prices")["spots" if spot else "perps"][(v, c)]
            ref = self.m.price_at(c, b["at"]) if spot else b["mid"]
            q, more = max_size(b[way], ref, way, lim)
            vol, oi = x["vol"], x.get("oi")
            rows.append(self._size_row(v, "spot exchange" if spot else "futures", q, more, vol, oi, b[way], ref, way, lim))
        if side != "short":
            for n in self.m.reg["chains"]:
                fair_n, q = self.m.price_at(c, self.m.pool_time(n)), 1000.0
                for _ in range(2):              # the cost of a first hop depends on the size, so look twice
                    lad = [(p, d) for p, d, _ in self._chain_ladder(c, n, way, max(100.0, min(q, 1e6)))]
                    q, more = max_size(lad, fair_n, way, lim) if lad else (0.0, False)
                if lad:
                    rows.append(self._size_row(n, "on-chain", q, more, None, None, lad, fair_n, way, lim))
        if chains:
            rows = [x for x in rows if x["place"] in chains]
        if not rows:
            raise Ask(f"I have no order book or pool for {c}" + (f" on {' or '.join(chains)}" if chains else "") + "." + ("" if c in self.m.basket() else " It is outside my fixed basket; live=true lets me ask the exchanges about it directly (they will see that you asked)."))
        rows.sort(key=lambda x: -x["just_right_usd"])
        b, R = rows[0], self.risk_model()
        vol = self.m.g("prices")["fair"][c]["vol"]
        sw = R.swing(c, 1)
        text = f"On {b['place']} up to about ${b['just_right_usd']:,.0f} of {c} is just right ({b['limited_by']}); past ${b['too_much_usd']:,.0f} is too much."
        small = [x["place"] for x in rows if x["just_right_usd"] < 100]
        out = dict(answer=text, places=rows[:max(1, int(top))], cannot_take_100_usd=small, limit_used=f"cost under {lim / 100:g}% one way, and no more than 1% of a day's volume or 2% of open positions")
        if usd:
            t = [x["place"] for x in rows if x["just_right_usd"] >= usd]
            pc = patient_cost_bps(usd, vol, sw)
            out["your_size"] = dict(usd=usd, fits=t[:10], verdict="just right" if t else "too much for any one place", if_spread_over_a_day_bps=r(pc, 1), share_of_all_volume=sig(usd / vol, 3) if vol else None)
            out["answer"] = (f"${usd:,.0f} of {c} is just right on {', '.join(t[:4])}." if t else f"${usd:,.0f} of {c} is too much for any one place at under {lim / 100:g}%. The most any one takes is ${b['just_right_usd']:,.0f} ({b['place']}). Split it, or spread it over a day (about {pc / 100:.2f}% by the square-root law)." if pc else out["answer"])
        if acct:
            dip = R.dip(c, "short" if side in ("short",) else "long", days)
            if dip:
                fit = acct * risk / 100 / dip
                out["your_account"] = dict(position_usd=round(min(fit, acct * 100)), why=f"1 time in 20, {c} moves {dip:.1%} against you within {days:g} days. This size keeps that loss to {risk:g}% of ${acct:,.0f}.", leverage_if_all_in=r(fit / acct, 2))
                out["answer"] += f" For your account, ${out['your_account']['position_usd']:,.0f} keeps a 1-in-20 bad stretch to {risk:g}%."
            else:
                out["your_account"] = "no price history for this coin, so I can't size the risk"
        out["how"] = "Walked down live order books and pools until the average cost hit your limit. Volume and open-position caps are rules of thumb. 'Too much' is where the cost passes three times your limit, or the visible book ends."
        out.update(self._frame("prices", "books", "pools", "history"))
        return self._complete(c, out)

    def _size_row(self, place, kind, q, more, vol, oi, lad, ref, way, lim):
        caps = [(q, f"cost reaches {lim / 100:g}%" if not more else "that is all the depth I can see")]
        if vol:
            caps.append((0.01 * vol, "1% of a day's volume"))
        if oi:
            caps.append((0.02 * oi, "2% of open positions"))
        just, why = min(caps)
        big, _ = max_size(lad, ref, way, lim * 3)
        grid = {f"{s:,}": r(cost_bps(lad, s, ref, way), 1) for s in (1000, 10000, 100000, 1000000)}
        return dict(place=place, kind=kind, just_right_usd=round(just), limited_by=why, too_much_usd=round(max(big, just)), cost_bps_at=grid)

    # ---------------------------------------------------------------- 3. arbitrage
    def arbitrage(self, asset=None, usd=5000, days=7, live=False, top=5):
        usd, days = self._num(usd, "usd", 10, 1e7, 5000), self._num(days, "days", 0.04, 90, 7)
        self.m.need("prices")
        coins = [self._coin(asset, live)] if asset else [c for c in self.m.basket() if c in self.m.g("prices")["fair"] and c not in STABLE]
        self.m.need("books", "pools", "gas", "bridges", "history", "funding_history", "wallets")
        R, spot, fund = self.risk_model(), [], []
        for c in coins:
            b = [x for x in self._spot(c, "buy", usd) if "skip" not in x]
            s = [x for x in self._spot(c, "sell", usd) if "skip" not in x]
            pr = [(-x["bps"] - y["bps"] - (x["gas_usd"] + y["gas_usd"]) / usd * 1e4, x, y) for x in b for y in s if x["place"] != y["place"]]
            if pr:
                net, x, y = max(pr, key=lambda z: z[0])
                both = x["kind"] == y["kind"] == "on-chain"
                br, secs, _ = self._bridge(y["place"], x["place"], usd) if both else (0.0, None, None)
                wait = (R.swing(c, 1) or 0.05) * math.sqrt((secs or 600) / 86400) * 1e4
                stuck, key = self._stuck(x["place"], y["place"], c), (c, x["place"], y["place"])
                pays = net * usd / 1e4 - br > 0 and net > 1
                born = self.d.gap("|".join(key), self.m.clock()) if self.d and pays else None
                spot.append(dict(coin=c, buy=x["place"], sell=y["place"], before_moving_money_usd=r(net * usd / 1e4), after_bridge_usd=r(net * usd / 1e4 - br), price_swing_while_waiting_bps=r(wait, 1), blocked=stuck, open_for_minutes=round((self.m.clock() - born) / 60) if born else None, real=pays and not stuck))
            L = {x["place"]: x for x in self._futures(c, "long", usd, days) if "skip" not in x and x["checked"]}
            S = {x["place"]: x for x in self._futures(c, "short", usd, days) if "skip" not in x and x["checked"]}
            busy = lambda x: usd <= 0.05 * (x["day_volume"] or 0)
            pr = [(-(a["total_bps"] + z["total_bps"]), a, z) for v, a in L.items() for w, z in S.items() if v != w and busy(a) and busy(z)]
            if pr:
                net, a, z = max(pr, key=lambda q: q[0])
                gap, fees = -(a["hold"] + z["hold"]), a["get_in"] + a["get_out"] + z["get_in"] + z["get_out"]
                bad = a["hold_range"][1] + z["hold_range"][1] + fees
                fund.append(dict(coin=c, long_on=a["place"], short_on=z["place"], forecast_usd=r(net * usd / 1e4), realistic_usd=r(net * usd / 1e4 * (HAIRCUT if net > 0 else 1)), bad_case_usd=r(-bad * usd / 1e4), gap_now_pct_year=r(z["funding_now"] - a["funding_now"], 1), gap_expected_pct_year=r(gap / 1e4 * 365 / days * 100, 1), forecast_tested=c in src.BASKET, days_to_cover_costs=r(fees / (gap / days), 1) if gap > 0 else None, real=net > 0))
        spot.sort(key=lambda x: -x["after_bridge_usd"])
        fund.sort(key=lambda x: (not (x["real"] and x["forecast_tested"]), not x["real"], -x["forecast_usd"]))      # tested coins first
        rs, rf = [x for x in spot if x["real"]], [x for x in fund if x["real"]]
        name = coins[0] if asset else f"{len(coins)} coins"
        if not rs and not rf:
            text = f"No. Across {name}, nothing at ${usd:,.0f} pays after costs right now."
            if spot:
                text += f" The best price gap ({spot[0]['coin']}: buy {spot[0]['buy']}, sell {spot[0]['sell']}) comes to ${spot[0]['after_bridge_usd']:,.2f}."
        else:
            bits = []
            if rs:
                bits.append(f"a price gap on {rs[0]['coin']} worth about ${rs[0]['after_bridge_usd']:,.2f} (buy {rs[0]['buy']}, sell {rs[0]['sell']}), but only if you already hold money and coins on both sides" + (f" (it has been open for {rs[0]['open_for_minutes']} minutes, so something is probably stopping people from taking it)" if (rs[0]["open_for_minutes"] or 0) >= 10 else ""))
            if rf:
                y, t = rf[0], FUND["pairs_test"]["tool says it pays"]
                bits.append(f"a holding-cost gap on {y['coin']} worth perhaps ${y['realistic_usd']:,.2f} over {days:g} days (long {y['long_on']}, short {y['short_on']}). " + (f"Treat it as a bet: past calls like it earned about half the forecast and lost money {1 - t['paid']:.0%} of the time" if y["forecast_tested"] else "I have not tested that forecast on stocks and metals"))
            text = f"Small, on ${usd:,.0f}: " + "; and ".join(bits) + "."
        out = dict(answer=text, price_gaps=spot[:top], holding_cost_gaps=fund[:top], coins_checked=len(coins))
        if not asset:
            wide = self._wide_gaps(days)
            out["biggest_gaps_all_coins"] = wide
        out["how"] = "Price gaps: best buy against best sell at your size, after fees, depth, gas and the bridge back. Holding-cost gaps: long where it is cheap, short where it pays, after four sets of fees, using the forecast gap (gaps shrink) and not today's. 'realistic' is the forecast cut to what past calls really earned."
        out["tested"] = dict(note="Holding-cost calls on past weeks they were not fitted on, with fees and 2 bps of spread per trade charged. The average gain is not clearly above zero.", **FUND["pairs_test"])
        out["research"] = "Five addresses do over half of cross-chain arbitrage and it settles in seconds (arXiv 2501.17335). Of the top funding gaps in a 26-exchange study, only 40% paid after costs (Zhivkov 2026)."
        out.update(self._frame("prices", "books", "pools"))
        if asset:
            return self._complete(coins[0], out)
        got, tried = (sum(z) for z in zip(*(self.m.coverage(c)[:2] for c in coins)))
        out["complete"] = got >= 0.75 * tried
        if not out["complete"]:
            out["answer"] = f"INCOMPLETE: I could only read {got} of {tried} places. Ask again in a minute. " + out["answer"]
        return out

    def _wide_gaps(self, days, top=6):
        """Every coin on every futures venue, not just the basket. Books are not checked, so this is a list to look at, not to act on."""
        by = {}
        for (v, c), x in self.m.g("prices")["perps"].items():
            if (x["vol"] or 0) > 2e6 and (x["oi"] or 2e6) > 1e6:
                by.setdefault(c, []).append((x["funding"], v, x["fee"] if x["fee"] is not None else src.FEES[v][0]))
        out = []
        for c, v in by.items():
            if len(v) < 2:
                continue
            md = median([z[0] for z in v])
            g = [(funding_guess(f, md, days)[0], f, n, fee) for f, n, fee in v]
            lo, hi = min(g), max(g)
            net = (hi[0] - lo[0]) / 100 * days / 365 * 1e4 - 2 * (hi[3] + lo[3])
            if net > 0:
                out.append(dict(coin=c, long_on=lo[2], short_on=hi[2], now_pct_year=[r(lo[1], 1), r(hi[1], 1)], expected_after_fees_bps=r(net, 1), note="depth not checked"))
        return sorted(out, key=lambda x: -x["expected_after_fees_bps"])[:top]

    # ---------------------------------------------------------------- one coin into another
    def _swap_cost(self, a, b, n, usd):
        """Cheapest way to turn $usd of a into b on one chain, in bps against the market rate. None if it can't be done."""
        t, ways = self.m.pool_time(n), []
        lad = self.m.chain_ladders(b, n, "buy", a).get("direct")
        if lad:
            k = cost_bps([(p, d) for p, d, _ in lad], usd, self.m.price_at(b, t), "buy")
            if k is not None:
                ways.append((k, split(lad, usd), "direct"))
        if not (a in STABLE and b in STABLE):       # through dollars: sell one, buy the other
            x = None if a in MAIN else self._chain_cost(a, n, "sell", usd)
            y = None if b in MAIN else self._chain_cost(b, n, "buy", usd)
            if (a in MAIN or x) and (b in MAIN or y):
                ways.append(((x[0] if x else 0) + (y[0] if y else 0), {**(x[2] if x else {}), **(y[2] if y else {})}, "through dollars" if x and y else (x or y)[3]))
        return min(ways, key=lambda w: w[0]) if ways else None

    def _swap_book(self, v, a, b, usd):
        """The same on an exchange: sell a, then buy b. Fees are inside the books."""
        P, B, k = self.m.g("prices")["spots"], self.m.g("books"), 0.0
        home = {"Coinbase spot": {"USD", "USDC"}, "Kraken spot": {"USD"}}.get(v, {"USDT"})
        for c, side in ((a, "sell"), (b, "buy")):
            if c in home:
                continue
            if (v, c) not in B or (c in STABLE and P[(v, c)]["quote"] not in home):
                return None
            q = cost_bps(B[(v, c)][side], usd, self.m.price_at(c, B[(v, c)]["at"]), side)
            if q is None:
                return None
            k += q
        return k

    def swap(self, sell="USDC", buy="USDT", usd=None, rank=None, max_cost_pct=None, only=None, live=False, chains=None, top=8):
        if rank not in (None, "deepest", "cheapest"):
            raise Ask("rank must be deepest or cheapest.")
        if only not in (None, "chain", "exchange"):
            raise Ask("only must be chain or exchange.")
        rank = rank or ("cheapest" if usd else "deepest")
        chains = [self._chain(x) for x in chains] if chains else None
        usd = self._num(usd, "usd", 1, 1e9) if usd is not None else None
        self.m.need("prices")
        a, b = self._coin(sell, live, True), self._coin(buy, live, True)
        if a == b:
            raise Ask("Those are the same coin.")
        lim = self._num(max_cost_pct, "max_cost_pct", 0.001, 10, 0.05 if a in STABLE and b in STABLE else 0.5) * 100
        self.m.need("books", "pools", "gas", "safety")
        size, rows, tried = usd or 10000, [], 0

        def deep(cost):
            """Largest size under the limit, by halving. Cost never falls as size grows."""
            if (cost(100) or 1e9) > lim:
                return 0.0
            lo, hi = 100.0, 5e8
            for _ in range(26):
                m = math.sqrt(lo * hi)
                k = cost(m)
                lo, hi = (m, hi) if k is not None and k <= lim else (lo, m)
            return lo
        if only != "exchange":
            for n in self.m.reg["chains"]:
                first = self._swap_cost(a, b, n, 100)
                if first is None:
                    continue
                f = lambda z, n=n: (w := self._swap_cost(a, b, n, z)) and w[0]
                at, g = self._swap_cost(a, b, n, size), self.m.g("gas").get(n, {}).get("swap_usd")
                rows.append(dict(place=n, kind="on-chain", most_usd=deep(f), cost=at[0] if at else None, gas=g, pools={k if isinstance(k, str) else k[0]: round(v) for k, v in sorted(at[1].items(), key=lambda z: -z[1])[:4]} if at else None, weak=first[0] < -2 and a in STABLE and b in STABLE))
        if only != "chain":
            for v in src.BOOKS:
                if v.endswith(" spot"):
                    f = lambda z, v=v: self._swap_book(v, a, b, z)
                    if f(100) is not None:
                        rows.append(dict(place=v, kind="exchange", most_usd=deep(f), cost=f(size), gas=0.0, pools=None, weak=False, fee_read=src.FEES[v][1]))
        if not rows:
            raise Ask(f"I found no pool or order book that turns {a} into {b}.")
        if live and "USDC" in (a, b) and only != "exchange":
            self.m._tick()
            for x in sorted((x for x in rows if x["kind"] == "on-chain" and x["cost"] is not None), key=lambda x: x["cost"])[:4]:
                q = self.m.router_quote(x["place"], b if a == "USDC" else a, "buy" if a == "USDC" else "sell", size)
                if q is not None and q < x["cost"]:
                    x["cost"], x["live"] = q, True
        all_in = lambda x: 1e9 if x["cost"] is None else x["cost"] + (x["gas"] or 0) / size * 1e4
        everywhere = max(rows, key=lambda x: x["most_usd"])
        if chains:
            rows = [x for x in rows if x["place"] in chains]
            if not rows:
                raise Ask(f"I found no pool that turns {a} into {b} on {' or '.join(chains)}. The most room is on {everywhere['place']}.")
        by_depth = sorted(rows, key=lambda x: -x["most_usd"])
        low = min((all_in(x) for x in rows if not x["weak"]), default=min(all_in(x) for x in rows))
        # places within a hundredth of a percent are a tie, and a tie goes to the one with the most room
        by_cost = sorted(rows, key=lambda x: (x["weak"], max(0.0, all_in(x) - low - 1.0), -x["most_usd"]))
        rate, pct = self.m.price(a) / self.m.price(b), f"{lim / 100:g}%"
        cash = lambda v: f"${v / 1e6:,.1f}m" if v >= 1e6 else f"${v:,.0f}"
        fee = lambda x: "under 0.01%" if all_in(x) < 1 else f"{all_in(x) / 100:.2f}%"
        d, c = by_depth[0], by_cost[0]
        if chains and len(rows) == 1:
            deepest = f"On {d['place']} you can turn about {cash(d['most_usd'])} of {a} into {b} before it costs more than {pct}." + (f" The most room is on {everywhere['place']}: {cash(everywhere['most_usd'])}." if everywhere is not d else " No other place I read has more.")
        else:
            deepest = f"{d['place']} has the most room to turn {a} into {b}: about {cash(d['most_usd'])} before it costs more than {pct}." + (" Next: " + ", ".join(f"{x['place']} {cash(x['most_usd'])}" for x in by_depth[1:4]) + "." if len(by_depth) > 1 else "")
        if c["cost"] is None:
            cheap = f"No single place here can turn ${size:,.0f} of {a} into {b}."
        else:
            cheap = f"${size:,.0f} costs {fee(c)} on {c['place']}" + (f", gas of ${c['gas']:.2f} included" if (c["gas"] or 0) >= 0.005 else "") + f": you get about {(lambda v: f'{v:,.0f}' if v >= 1000 else f'{v:.5g}')(size / self.m.price(b) * (1 - all_in(c) / 1e4))} {b}."
        text = f"{deepest} {cheap}" if rank == "deepest" else f"{cheap} {deepest}"
        if usd and rank == "deepest":
            text = (f"Yes, ${usd:,.0f} fits. " if d["most_usd"] >= usd else f"No, ${usd:,.0f} is too much for one go. ") + text
        order = by_depth if rank == "deepest" else by_cost
        out = dict(answer=text, market_rate=f"1 {a} = {rate:.5g} {b}", size_checked_usd=size, places=[{k: v for k, v in dict(place=x["place"], kind=x["kind"], room_usd=round(x["most_usd"]), cost_pct=r(x["cost"] / 100, 4) if x["cost"] is not None else None, gas_usd=sig(x["gas"], 3) if x["gas"] is not None else None, pools=x["pools"], live_quote=x.get("live"),
                   note=f"{b} on this chain trades a little below the main one, so the low cost is a weaker coin, not a bargain" if x["weak"] else "fee not confirmed on the venue's own page" if x.get("fee_read") is False else None).items() if v is not None} for x in order[:max(1, int(top))]], places_compared=len(rows))
        out["how"] = f"'Room' is how much you could swap in one go before the cost passes {pct} against the market rate. Pool states and pool quotes are read from the chains for a fixed list of sizes, so your size is not sent anywhere. Exchange costs include the standard fee; some discount this pair."
        out["not_covered"] = "Solana pools, private dealers (routers may do better), and pool types I don't read yet."
        out.update(self._frame("prices", "books", "pools", "gas"))
        lost = [n for n in self.m.reg["chains"] if not self.m.g("pools").get("facts", {}).get(n)]
        out["complete"] = len(lost) <= 3 and "Ethereum" not in lost
        if not out["complete"]:
            out["answer"] = f"INCOMPLETE: I could not read {', '.join(lost)}. Ask again in a minute. " + out["answer"]
        return out

    # ---------------------------------------------------------------- interest
    def rates(self, asset="USDC", top=8):
        self.m.need("prices", "lending", "safety")
        c = self._coin(asset, dollars=True)
        L = [x for x in self.m.g("lending") if x["coin"] == c]
        if not L:
            raise Ask(f"I have no lending rates for {c}. I cover: " + ", ".join(sorted({x["coin"] for x in self.m.g("lending")})) + ".")
        # a lender's main pool first; side markets have their own rules and risks, and come after
        earn = sorted((x for x in L if x["supply"] > 0), key=lambda x: (not x["main"], -x["supply"]))
        bor = sorted((x for x in L if x["borrow"] and x["borrow"] >= x["supply"]), key=lambda x: (not x["main"], x["borrow"]))
        side = max((x for x in earn if not x["main"]), key=lambda x: x["supply"], default=None)
        text = (f"Best rate for lending {c}: {earn[0]['supply']:.2f}% a year on {earn[0]['where']}, {earn[0]['chain']}" + (f" (30-day average {earn[0]['usual']:.2f}%)" if earn[0]["usual"] is not None else "") + "." if earn else f"Nobody pays for lending {c} right now.") + (f" Cheapest to borrow: {bor[0]['borrow']:.2f}% on {bor[0]['where']}, {bor[0]['chain']}." if bor else "")
        if side and earn[0]["main"] and side["supply"] > earn[0]["supply"]:
            text += f" A side market on {side['where']}, {side['chain']} shows {side['supply']:.2f}%, but those have their own rules: read them first."
        show = lambda x, k: dict(note=None if x["main"] else "side market", chain=x["chain"], where=x["where"], pct_year=x[k], usual=x["usual"] if k == "supply" else None, rewards_on_top=x["rewards"] if k == "supply" else None, size_usd=x["size_usd"], share_lent_out=x["in_use"])
        return dict(answer=text, earn=[{k: v for k, v in show(x, "supply").items() if v is not None} for x in earn[:top]], borrow=[{k: v for k, v in show(x, "borrow").items() if v is not None} for x in bor[:top]], how="Lending pools over $3m from a fixed list of known lenders, base rate only. Rates move daily; compare with the 30-day average. When most of a pool is lent out you may wait to withdraw.", **self._frame("lending"))

    # ---------------------------------------------------------------- moving money
    def bridge(self, from_chain, to_chain, usd=1000):
        usd = self._num(usd, "usd", 1, 1e8, 1000)
        a, b = self._chain(from_chain), self._chain(to_chain)
        if a == b:
            raise Ask("Those are the same chain.")
        self.m.need("prices", "bridges")
        x = self.m.g("bridges").get((a, b))
        if not x:
            raise Ask(f"I have no USDC bridge price from {a} to {b}. I read these chains: " + ", ".join(sorted({k for p in self.m.g("bridges") for k in p})) + ".")
        cost, secs, note = self._bridge(a, b, usd)
        return dict(answer=f"Moving ${usd:,.0f} of USDC from {a} to {b} costs about ${cost:,.2f} and usually takes {secs} seconds." + (f" It is {note}." if note else ""), cost_usd=r(cost, 4), seconds=secs, fills_instantly_up_to_usd=round(x["instant_max"]), how="Across bridge, USDC only, priced for a fixed $10,000 and scaled to your size. Other bridges may differ. Gas to send it is extra.", **self._frame("bridges"))

    # ---------------------------------------------------------------- 4. risk
    def risk(self, asset, side="long", days=7, leverage=None, live=False):
        side = {"buy": "long", "sell": "short"}.get(str(side).lower(), str(side).lower())
        if side not in ("long", "short"):
            raise Ask("side must be long or short.")
        days = self._num(days, "days", 0.04, 365, 7)
        lev = self._num(leverage, "leverage", 1, 200) if leverage is not None else None
        self.m.need("prices")
        c = self._coin(asset, live)
        self.m.need("history", "context")
        R = self.risk_model()
        s = R.swing(c, days)
        if s is None:
            raise Ask(f"I have no hourly history for {c}." + ("" if c in self.m.basket() else " It is outside my fixed basket; live=true lets me fetch it (Binance will see that you asked)."))
        dips = {f"{k:.0%}": r(R.dip(c, side, days, k), 4) for k in (0.5, 0.2, 0.05, 0.01)}
        table = {f"{x}x": r(R.touch(c, side, wipeout_distance(x), days), 3) for x in (2, 3, 5, 10, 20, 50)}
        safe = max((x for x in range(1, 101) if R.touch(c, side, wipeout_distance(x), days) <= 0.05), default=1)
        word = "falls" if side == "long" else "rises"
        out = dict(answer=f"{c} normally moves about {s:.1%} in {days:g} days. 1 time in 20 it {word} {dips['5%']:.1%} against a {side} at some point. Up to {safe}x keeps the chance of being closed out under 5%.", normal_move=r(s, 4), yearly_swings=r(R.swing(c, 1) * math.sqrt(365), 3), chance_and_size_of_move_against_you=dips, chance_of_wipeout_by_leverage=table, highest_leverage_under_5pct=safe)
        if lev:
            p = R.touch(c, side, wipeout_distance(lev), days)
            out["your_leverage"] = dict(leverage=lev, closed_out_if_price_moves=r(wipeout_distance(lev), 4), chance=r(p, 3))
            out["answer"] += f" At {lev:g}x the chance is about {p:.0%}."
        v = R.var.get(c)
        calm = sum(x < v[-1] for x in v) / len(v)
        out["today_compared"] = f"yesterday was wilder than {calm:.0%} of the last {len(v)} days"
        o = self.m.g("context").get("options_" + c.lower())
        if o:
            out["options_market"] = o
        h = RISK["har"][str(min((1, 3, 7, 14, 30), key=lambda z: abs(z - days)))]
        out["tested"] = f"Fitted on one year, scored on the next, {RISK['coins']} coins: forecast against what happened, correlation {h['corr']}; beat the usual method (EWMA) in {h['beats_ewma']} coins. Wipeout check [side, distance, we said, happened]: {[z[:4] for z in h['wipeout_check']]}"
        out["how"] = "HAR risk model (Corsi 2009): blends the last 1, 7, 30 and 90 days with the whole market. Chances come from how far coins really dipped in the past, scaled to today's risk. Close-out distance is about 90% of 1/leverage; your venue's exact rule wins."
        if days > 30:
            out["warning"] = "beyond 30 days this is stretched, not tested"
        if self.d:
            self.d.say("dip", c, side, 0, days, "", "", dict(drop=dips["5%"], chance=0.05), at=self.m.clock())
        out.update(self._frame("prices", "history"))
        return out

    # ---------------------------------------------------------------- 5. the mix
    def mix(self, coins=None, method="min_variance", max_each_pct=None, usd=None, qubo=False, pick=None):
        try:
            import numpy as np
        except ImportError:
            raise Ask("The portfolio question needs one extra package on this machine: python -m pip install numpy") from None
        from . import portfolio as pf
        methods = {"min_variance": pf.min_variance, "hrp": pf.hrp, "inverse_risk": pf.inverse_vol, "min_cvar": pf.min_cvar, "equal": None}
        if method not in methods:
            raise Ask("method must be one of: " + ", ".join(methods))
        usd = self._num(usd, "usd", 10, 1e9) if usd is not None else None
        self.m.need("prices", "history")
        H = self.m.g("history")
        if coins:
            coins = [x.strip() for x in coins.split(",")] if isinstance(coins, str) else list(coins)
            coins = list(dict.fromkeys(self._coin(x) for x in coins if x))
        else:
            coins = [c for c in src.BASKET if c in H]
        have, miss = [c for c in coins if c in H], [c for c in coins if c not in H]
        day = int(self.m.clock() // 86400)
        close = {}
        for c in have:
            close[c] = {h // 24: p for h, _, _, p, _ in H[c] if h // 24 < day}
        short = [c for c in have if len(close[c]) < 91]
        have = [c for c in have if c not in short]
        if len(have) < 2:
            raise Ask("I need at least two coins with 90 days of history. My basket: " + ", ".join(src.BASKET))
        # 25% is what the study used, on 20 coins. With a handful, that would force an equal split and call it a choice.
        cap = self._num(max_each_pct, "max_each_pct", 1, 100) / 100 if max_each_pct is not None else max(0.25, min(1, 2 / len(have)))
        days = sorted(set.intersection(*(set(close[c]) for c in have)))[-121:]
        P = np.array([[close[c][d] for c in have] for d in days])
        X = P[1:] / P[:-1] - 1
        S = pf.shrink(X)
        w = np.full(len(have), 1 / len(have)) if method == "equal" else pf.min_cvar(X, cap) if method == "min_cvar" else pf.min_variance(S, cap) if method == "min_variance" else methods[method](S)
        # today's risk level: the model says how wild each coin is now, history says how they move together
        R, sd = self.risk_model(), np.sqrt(np.diag(S))
        now = np.array([(R.swing(c, 30) or sd[i] * 30 ** .5) / 30 ** .5 for i, c in enumerate(have)])
        N = S / np.outer(sd, sd) * np.outer(now, now)
        yr = lambda z: float(np.sqrt(z @ N @ z) * 365 ** .5)
        eq, tail = np.full(len(have), 1 / len(have)), lambda z: float(-np.sort(X @ z)[:max(1, len(X) // 20)].mean())
        order = np.argsort(-w)
        W = {have[i]: r(float(w[i]) * 100, 1) for i in order if w[i] > 0.002}
        btc = yr(np.eye(len(have))[have.index("BTC")]) if "BTC" in have else None
        cmpd = dict(this_mix=r(yr(w), 3), equal_split=r(yr(eq), 3), btc_only=r(btc, 3))
        than = lambda x: "about the same" if abs(x - yr(w)) < 0.01 else f"calmer, {x:.0%}" if x < yr(w) else f"wilder, {x:.0%}"
        text = f"This mix would swing about {yr(w):.0%} a year. An equal split: {than(yr(eq))}." + (f" Only BTC: {than(btc)}." if btc else "")
        T = MIX["table"]
        out = dict(answer=text, weights_pct=W, yearly_swings=cmpd, average_worst_1_in_20_day=dict(this_mix=r(tail(w), 4), equal_split=r(tail(eq), 4)), method=method, days_used=len(X), left_out=miss + short)
        out["most_in_one_coin_pct"] = r(cap * 100, 1)
        if cap * len(have) <= 1:
            out["warnings"] = [f"a limit of {cap:.0%} each across {len(have)} coins leaves only an equal split, so nothing was chosen here"]
        if usd:
            out["dollars"] = {c: round(usd * x / 100) for c, x in W.items()}
        out["tested"] = dict(years=MIX["years"], note=f"Coins picked each month with only what was known then; {MIX['later_delisted']:.0%} of picks were later delisted. Costs charged.", columns=MIX["columns"], results={k: T[k] for k in ("min variance", "HRP", "min CVaR", "inverse risk", "equal split", "BTC only")})
        out["how"] = "Risk only, no return forecasts: how each coin moves and how they move together (Ledoit-Wolf shrinkage), then the calmest mix under your cap. The best-tested method here is min_variance."
        if qubo:
            from .qubo import build
            out["qms_job"] = {k: v for k, v in build(have, N * 30, cap, pick).items() if k != "terms"}
        out.update(self._frame("prices", "history"))
        return out

    # ---------------------------------------------------------------- 6. QWAP
    def qwap(self, usd=None, max_cost_pct=1, top=8):
        lim = self._num(max_cost_pct, "max_cost_pct", 0.31, 20, 1) / 100
        usd = self._num(usd, "usd", 0.01, 1e9) if usd is not None else None
        self.m.need("prices", "qwap")
        q = self.m.g("qwap")
        if not q:
            raise Ask("QWAP could not be read right now: " + "; ".join(self.m.problems.get("qwap", [])))
        fair = {"USDC": 1.0, "USDT": 1.0, "WETH": self.m.price("ETH"), "WBTC": self.m.price("BTC")}
        P = [p for p in q["pools"] if p["s0"] and p["s1"] and p["x"] > 0 and p["y"] > 0]
        # QMS has no market outside this testnet: take its price from its deepest dollar pool
        d = [(p["x"], p["x"] / p["y"]) if p["s0"] in ("USDC", "USDT") else (p["y"], p["y"] / p["x"]) for p in P if {p["s0"], p["s1"]} & {"USDC", "USDT"} and "WQMS" in (p["s0"], p["s1"])]
        fair["WQMS"] = max(d)[1] if d else None
        rows, fee = [], q["fee"]
        for p in P:
            f0, f1 = fair.get(p["s0"]), fair.get(p["s1"])
            if not f0 or not f1:
                continue
            for a, b, x, y, fa, fb in ((p["s0"], p["s1"], p["x"], p["y"], f0, f1), (p["s1"], p["s0"], p["y"], p["x"], f1, f0)):
                if a in ("USDC", "USDT") and b not in ("USDC", "USDT"):
                    continue                    # one row per pool: price of a, paid in b
                here = y / x * fb
                # spending z of b returns x*z*(1-fee)/(y+z*(1-fee)); average price against fair stays under the limit
                off = here / fa - 1
                room = (1 + lim) * (1 - fee) / (1 + off) - 1
                most = max(0.0, room * y / (1 - fee)) * fb
                row = dict(pool=f"{a}/{b}", price_here=sig(here, 6), fair_price=sig(fa, 6), off_by_pct=r(off * 100, 2), pool_usd=r(x * fa + y * fb), just_right_buy_usd=r(most))
                if usd:
                    z = usd / fb * (1 - fee)
                    row["your_buy_costs_pct"] = r(((usd / (x * z / (y + z))) / fa - 1) * 100, 2)
                rows.append(row)
                break
        rows.sort(key=lambda x: -x["pool_usd"])
        good = [x for x in rows if x["just_right_buy_usd"] >= (usd or 100)]
        trap = [x for x in rows if x["just_right_buy_usd"] < 1]
        text = f"QWAP is pools, not an order book, so 'just right' is a size. {len(good)} of {len(rows)} known pools can take ${usd or 100:,.0f} for under {lim:.1%}."
        if good:
            text += f" Deepest: {good[0]['pool']}, up to ${good[0]['just_right_buy_usd']:,.0f}."
        if trap:
            text += f" Avoid {', '.join(x['pool'] for x in trap[:4])}: even $1 costs more than {lim:.1%}."
        lag = self.m.clock() - q["block_time"] if q.get("block_time") else None
        return dict(answer=text, pools=rows[:max(1, int(top))], pools_on_qwap=q["count"], pools_of_unknown_tokens=q["count"] - len(P), last_block_seconds_ago=r(lag, 0), note="Testnet: these tokens have no real value. WQMS is priced from its own deepest pool, so it cannot look wrong here.", how="x*y=k with a 0.3% fee, read from the chain. Fair prices come from the real market.", **self._frame("prices", "qwap"))

    # ---------------------------------------------------------------- 7. everything on one coin
    def coin(self, asset, live=False):
        self.m.need("prices")
        c = self._coin(asset, live, True)
        if c in STABLE:
            self.m.need("safety", "lending")
            x, p = self.m.g("safety").get("dollars", {}).get(c), self.m.price(c)
            best = max((z for z in self.m.g("lending") if z["coin"] == c), key=lambda z: z["supply"], default=None)
            return dict(answer=f"{c} trades at ${p:.4f}" + (f". About ${x['supply_usd'] / 1e9:,.1f}bn exists, {abs(x['month'] or 0):.1%} {'less' if (x['month'] or 0) < 0 else 'more'} than a month ago" if x else "") + ". " + ("That is within its normal range. " if abs(p - 1) < 0.005 else "That is further from a dollar than usual. ") + "I can't judge what backs it.", supply=x, best_lending_rate=best, how="Price from exchanges, supply from DefiLlama. A steady price is not proof of safety: failed dollar coins looked steady until they weren't.", **self._frame("prices", "safety", "lending"))
        self.m.need("books", "pools", "gas", "history", "lending", "context", "funding_history")
        P, R = self.m.g("prices"), self.risk_model()
        f = P["fair"][c]
        pr = sorted(((x["funding"], v, x) for (v, k), x in P["perps"].items() if k == c), key=lambda z: z[0])
        H = self.m.g("history").get(c)
        px = f["price"]
        ch = {n: r(px / H[-1 - h][3] - 1, 4) for n, h in (("day", 24), ("week", 168), ("month", 720), ("3 months", 2160)) if H and len(H) > h} if H else {}
        depth = {n: {w: round(max_size([(p, d) for p, d, _ in l], px, w, 50)[0]) for w in ("buy", "sell") if (l := self.m.chain_ladders(c, n, w).get("direct"))} for n in self.m.reg["chains"]}
        lend = [x for x in self.m.g("lending") if x["coin"] == c]
        oi, vol = sum(x["oi"] or 0 for *_, x in pr), f["vol"]
        out = dict(answer=f"{c} is ${px:,.6g} ({f['readings']} readings agree" + (f" within {f['spread_bps'] / 100:.2f}%" if f["spread_bps"] is not None else "") + f"). It trades about ${vol:,.0f} a day" + (f", {f['spot_vol'] / vol:.0%} of it spot." if vol else "."),
                   price=dict(fair=sig(px, 7), change=ch, readings=f["readings"], ignored_as_wrong=f["odd"]), day_volume_usd=round(vol), open_positions_usd=round(oi), market_cap_usd=self.m.g("context").get("market_caps", {}).get(c),
                   funding_pct_year=dict(middle=r(median([z[0] for z in pr]), 1), cheapest_for_longs=[[v, r(x, 1)] for x, v, _ in pr[:3]], cheapest_for_shorts=[[v, r(x, 1)] for x, v, _ in pr[-3:][::-1]], markets=len(pr), expected_next_week=r(funding_guess(m0, m0, 7)[0], 1) if (m0 := median([z[0] for z in pr])) is not None else None),
                   futures_premium_bps=r(median([(x["mark"] / px - 1) * 1e4 for *_, x in pr]), 1), trade_size_within_half_percent_usd={k: v for k, v in depth.items() if v},
                   risk=dict(normal_day=r(R.swing(c, 1), 4), normal_week=r(R.swing(c, 7), 4), normal_month=r(R.swing(c, 30), 4)) if R.swing(c, 1) else None,
                   lending=dict(earn=[dict(chain=x["chain"], where=x["where"], pct=x["supply"], rewards=x["rewards"], usual=x["usual"]) for x in sorted((z for z in lend if z["supply"] > 0.005), key=lambda z: -z["supply"])[:4]], borrow=[dict(chain=x["chain"], where=x["where"], pct=x["borrow"]) for x in sorted((z for z in lend if z["borrow"] is not None), key=lambda z: z["borrow"])[:3]]) if lend else None,
                   options=self.m.g("context").get("options_" + c.lower()), onchain=self.m.g("context").get("onchain_" + c.lower()), solana=self.m.g("context").get("solana", {}).get("prices", {}).get(c), **self._frame("prices", "books", "pools", "lending", "context"))
        return {k: v for k, v in out.items() if v is not None}

    # ---------------------------------------------------------------- 8. chains
    def chains(self, usd=1000, asset="ETH", chains=None):
        chains = [self._chain(x) for x in chains] if chains else list(self.m.reg["chains"])
        usd = self._num(usd, "usd", 10, 1e7, 1000)
        self.m.need("prices", "pools", "gas", "bridges", "safety", "lending")
        c, out = self._coin(asset), []
        facts, S = self.m.g("pools").get("facts", {}), self.m.g("safety").get("chains", {})
        for n in chains:
            g, k = self.m.g("gas").get(n), self._chain_cost(c, n, "buy", usd)
            t = facts.get(n, {}).get("block_time")
            lag = None if not t else max(0, self.m.when["pools"] - t)
            h = [x for x in self.m.g("safety").get("hacks", []) if n in x["chains"]]
            e = max((x["supply"] for x in self.m.g("lending") if x["chain"] == n and x["coin"] == "USDC"), default=None)
            to = [x["bps"] * usd / 1e4 + x["flat"] for (a, b), x in self.m.g("bridges").items() if b == n]
            out.append(dict(chain=n, swap_gas_usd=sig(g["swap_usd"], 3) if g else None, buy_cost_bps=r(k[0], 1) if k else None, bridge_in_usd=r(median(to), 2) if to else None, best_usdc_rate_pct=e, hacks_last_year=len(h), hacked_usd=sum(x["usd"] for x in h), slow=bool(lag and lag > 120), **S.get(n, {})))
        ok = [x for x in out if x["buy_cost_bps"] is not None]
        ok.sort(key=lambda x: x["buy_cost_bps"] + (x["swap_gas_usd"] or 0) / usd * 1e4)
        rest = [x for x in out if x["buy_cost_bps"] is None]
        return dict(answer=(f"Cheapest chain to buy ${usd:,.0f} of {c} right now: {ok[0]['chain']}." if ok else f"No chain I read can take ${usd:,.0f} of {c}."), chains=ok + rest, dollars=self.m.g("safety").get("dollars"), how="Gas and pools read from each chain. Stage is L2BEAT's safety rating (2 is safest). Hacks are of apps on that chain, from DefiLlama's list; exchange hacks are left out.", **self._frame("pools", "gas", "bridges", "safety"))

    # ---------------------------------------------------------------- 9. background, evidence, sources
    def background(self):
        self.m.need("prices", "context", "safety")
        c = dict(self.m.g("context"))
        c.pop("market_caps", None)
        f = [x["funding"] for (v, k), x in self.m.g("prices")["perps"].items() if (x["vol"] or 0) > 5e6]
        c["funding_all_markets"] = dict(middle_pct_year=r(median(f), 1), share_negative=r(sum(x < 0 for x in f) / len(f), 2), markets=len(f)) if f else None
        c["dollars"] = self.m.g("safety").get("dollars")
        g = c.get("fear_and_greed", {}).get("now")
        return dict(answer=(f"Fear and greed is {g} out of 100. " if g is not None else "") + f"Use this as background only: none of the {len(SIGNALS['timing'])} market-timing signals I tested predicted Bitcoin's next week.", **c, **self._frame("context", "safety"))

    def evidence(self):
        t = FUND["rule_test"]["cost_bps_and_rule_saving"]
        today = t["today's cheapest"][0]
        return dict(answer="What was tested, on what, and what failed.",
                    works=[f"Risk forecast: beat the usual method in {RISK['har']['7']['beats_ewma']} coins for the next week, on a year it had not seen.", "Wipeout chances: close to what happened. See the check table.", f"Choosing the futures venue by fees and funding: {t['rule+history'][0]:.1f} bps a week against {min(t[v][0] for v in FUND['venues']):.1f} for the best fixed venue.", f"Calmest mix: {MIX['table']['min variance'][0]:.0%} yearly swings against {MIX['table']['equal split'][0]:.0%} for an equal split.", "Calm coins beat wild coins over the next week, in both halves of six years. The test charged trading costs but not the cost of shorting, and published studies disagree with each other."],
                    does_not_work=[f"Timing Bitcoin: 0 of {len(SIGNALS['timing'])} signals passed (fear and greed, stablecoin supply, VIX, options fear, on-chain activity and more).", f"Forecasting funding adds little: simply comparing today's rates costs {today:.1f} bps, my forecast {t['rule'][0]:.1f}, and only adding past funding improved it to {t['rule+history'][0]:.1f}.", f"The calmest mix is still not calmer than only holding BTC ({MIX['table']['BTC only'][0]:.0%}).", "Coins that rose last month tended to do worse next week, not better.", f"Holding-cost gaps are not free money: of {_p['cases']} past calls that looked like they paid, {_p['paid']:.0%} did, earning {_p['real_bps']:.0f} bps on average against {_p['expected_bps']:.0f} forecast (90% range {_p['range90'][0]:.0f} to {_p['range90'][1]:.0f})."],
                    venue_choice=dict(decisions=FUND["rule_test"]["decisions"], columns=["cost_bps_per_week", "rule_saves", "low", "high"], results=t, limits="30 big coins, 5 venues, 330 days; Hyperliquid 200 days. The last 40% of days were kept for scoring. Fees and funding only; past order books were not available."),
                    funding_miss={k: v["miss"] for k, v in FUND["horizons"].items()}, wipeout_check={k: v["wipeout_check"] for k, v in RISK["har"].items()}, risk_loss={k: v["test_loss"] for k, v in RISK["har"].items()}, mixes=MIX, picking_signals=SIGNALS["picking"], timing_signals=SIGNALS["timing"], signals_tried=SIGNALS["tried"], bar="|t| above 3 with both halves agreeing",
                    papers=["Corsi 2009, HAR risk model", "Barone-Adesi et al. 1999, filtered historical simulation", "Ledoit & Wolf 2004, shrinkage", "Lopez de Prado 2016, HRP", "Rockafellar & Uryasev 2000, CVaR", "Milionis et al. 2022, arXiv 2208.06046, pools against informed traders", "Donier & Bonart 2015, arXiv 1412.4503, square-root law on Bitcoin", "arXiv 2501.17335, cross-chain arbitrage", "He et al., arXiv 2212.06888, perpetual futures", "Zhivkov 2026, funding across 26 exchanges", "Angeris et al. 2022, arXiv 2204.05238, routing across pools", "Harvey, Liu & Zhu 2016, raising the bar when many signals are tried"])

    def sources(self):
        self.m.need("prices")
        h = self.m.f.health
        good, bad = {k: v for k, v in h.items() if v["ok"]}, {k: v["last_error"] for k, v in h.items() if not v["ok"]}
        return dict(answer=f"{len(good)} servers answered, {len(bad)} did not. {self.m.g('prices').get('rows', 0):,} market rows, {len(self.m.g('prices').get('fair', {})):,} tickers, {len(self.m.reg['pools'])} pools on {len(self.m.reg['chains'])} chains.", not_answering=bad, had_errors={k: dict(failed=v["bad"], last=v["last_error"]) for k, v in good.items() if v["bad"]}, groups={g: dict(age_seconds=self.m.age(g), problems=len(self.m.problems.get(g, []))) for g in self.m.when if isinstance(g, str)}, requests_sent=len(self.m.f.log),
                    privacy="Every request is for a whole list or the same fixed basket, so no server learns which coin, size or direction you asked about. The one exception is live=true, which asks exchanges about the coin you name. Whichever AI reads your question does see it: on the command line that is Claude, through your own Claude Code sign-in, unless you add --rules.", version=__version__, registry_built=self.m.reg["built"])

    # ---------------------------------------------------------------- 10. the diary
    def paper_calls(self):
        """Once a day: write down what the rule would do for every basket coin, so its record can't be cherry-picked."""
        if not self.d:
            return 0
        self.m.need("prices", "books", "pools", "history", "funding_history")
        n = 0
        got, tried = (sum(z) for z in zip(*(self.m.coverage(c)[:2] for c in src.BASKET)))
        if got < 0.9 * tried:                   # half a market would put unfair calls in the diary
            return 0
        R = self.risk_model()
        for c in src.BASKET:
            for side in ("long", "short"):
                x = [z for z in self._futures(c, side, 10000, 7) if "skip" not in z and z["checked"]] if c in self.m.g("prices")["fair"] else []
                b = next((z for z in x if z["place"] == "Binance"), None)
                if x and b:
                    p = min(x, key=lambda z: z["total_bps"])
                    self.d.say("where", c, side, 10000, 7, p["place"], "Binance", dict(pick_trade_bps=p["get_in"] + p["get_out"], other_trade_bps=b["get_in"] + b["get_out"], expected_saving=b["total_bps"] - p["total_bps"]), 1, self.m.clock())
                    n += 1
                d = R.dip(c, side, 7)
                if d:
                    self.d.say("dip", c, side, 0, 7, "", "", dict(drop=d, chance=0.05), 1, self.m.clock())
                    n += 1
        return n

    def keep_diary(self):
        """Store what funding really was, and score old calls."""
        if not self.d:
            return
        self.m.need("prices", "funding_history", "history")
        self.d.save_funding([(v, c, d, x) for (v, c), h in self.m.g("funding_history").items() for d, x in h["daily"].items()])
        hr = int(self.m.clock() // 3600)
        self.d.save_seen([(v, c, hr, x["funding"]) for (v, c), x in self.m.g("prices")["perps"].items() if c in src.BASKET])

        def worst(c, side, a, b):
            h = [z for z in self.m.g("history").get(c, []) if a / 3600 <= z[0] < b / 3600]
            if len(h) < (b - a) / 3600 * 0.9:
                return None
            p = h[0][3]
            return 1 - min(z[2] for z in h) / p if side == "long" else max(z[1] for z in h) / p - 1
        self.d.settle(self.m.clock(), worst)

    def record(self):
        if not self.d:
            return dict(answer="The diary is off.")
        self.keep_diary()
        b = self.d.board()
        w = b.get("where")
        return dict(answer=(f"{w['scored']} venue calls scored so far: the pick saved {w['average_saving_bps']:.1f} bps on average against always using Binance (better {w['better']}, same {w['same']}, worse {w['worse']})." if w else f"Nothing to score yet: {b['waiting']} calls are waiting for their time to run out."), **b, how="Every call is saved when it is made and scored when its days are up, using the funding really charged. Trading costs use the books at the time of the call, for both sides.")
