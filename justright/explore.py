"""General questions about whole groups of markets: list and rank them, look back over time, compare depth side by side.

These are the building blocks a language model combines when a question does not fit one of the ready-made answers.
"""
import statistics as st
from . import sources as src
from .ladder import max_size

PLACES = ("all", "on_chain", "exchange")
GROUPS = ("market", "venue", "chain", "coin", "kind")


def money(v):
    return f"${v / 1e9:,.2f}bn" if v >= 1e9 else f"${v / 1e6:,.1f}m" if v >= 1e6 else f"${v:,.0f}"


class Explore:
    """Mixed into Answers. Uses self.m (the market) and the shared checks there."""

    def _rows(self, kinds, coins, venues, where, Ask):
        kinds = [str(k).lower() for k in kinds or []]
        bad = [k for k in kinds if k not in src.KINDS]
        if bad:
            raise Ask(f"kinds must be from: {', '.join(src.KINDS)}.")
        if where not in PLACES:
            raise Ask("where must be all, on_chain or exchange.")
        if coins:
            coins = {src.coin(c)[0] for c in coins}
        if venues:
            low = {v.lower(): v for v in src.PERP}
            pick = {full for want in venues for name, full in low.items() if str(want).lower() in name}
            if not pick:
                raise Ask("I don't read that venue. I read: " + ", ".join(src.PERP) + ".")
            venues = pick
            if gone := sorted(pick & set(self.m.g("prices").get("silent", []))):
                if len(gone) == len(pick):
                    raise Ask(f"{', '.join(gone)} did not answer this machine, so I can't say. It may be blocked where you are.")
        out = []
        for r in self.m.g("prices").get("all_perps", []):
            if kinds and self.m.kind(r) not in kinds or coins and r["coin"] not in coins or venues and r["venue"] not in venues:
                continue
            if where != "all" and (r["venue"] in src.ONCHAIN) != (where == "on_chain"):
                continue
            out.append(r)
        return out

    @staticmethod
    def _chain_name(v):
        return src.CHAIN_OF.get(v, "not on a chain (exchange)")

    # ---------------------------------------------------------------- list and rank
    def markets(self, kinds=None, coins=None, venues=None, where="all", group_by="venue", sort="volume", smallest_first=False, min_day_volume_usd=0, limit=15):
        from .answers import Ask, r as rnd
        if group_by not in GROUPS:
            raise Ask("group_by must be one of: " + ", ".join(GROUPS) + ".")
        if sort not in ("volume", "open_positions", "funding", "fee", "markets"):
            raise Ask("sort must be volume, open_positions, funding, fee or markets.")
        limit = int(self._num(limit, "limit", 1, 60, 15))
        self.m.need("prices", "kinds")
        rows = [r for r in self._rows(kinds, coins, venues, where, Ask) if (r["vol"] or 0) >= float(min_day_volume_usd or 0)]
        if not rows:
            raise Ask("No futures market matches that. Try fewer filters.")
        fee = lambda r: r["fee"] if r["fee"] is not None else src.FEES[r["venue"]][0]
        key = {"market": lambda r: (r["venue"], r["coin"], r["sym"]), "venue": lambda r: r["venue"], "chain": lambda r: self._chain_name(r["venue"]), "coin": lambda r: r["coin"], "kind": self.m.kind}[group_by]
        G = {}
        for r in rows:
            G.setdefault(key(r), []).append(r)
        total = sum(r["vol"] or 0 for r in rows)
        out = []
        for k, v in G.items():
            vol, oi = sum(r["vol"] or 0 for r in v), sum(r["oi"] or 0 for r in v)
            x = {"market": dict(venue=v[0]["venue"], coin=v[0]["coin"], kind=self.m.kind(v[0]), price=float(f"{v[0]['mark']:.6g}"))}.get(group_by, {group_by: k})
            x.update(day_volume_usd=round(vol), share_of_volume_pct=rnd(vol / total * 100, 1) if total else None, open_positions_usd=round(oi) if oi else None, funding_pct_year=rnd(st.median(r["funding"] for r in v), 1), taker_fee_pct=rnd(st.median(fee(r) for r in v) / 100, 4))
            if group_by != "market":
                x["markets"] = len(v)
                if group_by in ("venue", "chain", "kind"):
                    x["busiest"] = list(dict.fromkeys(r["coin"] for r in sorted(v, key=lambda r: -(r["vol"] or 0))))[:5]
                if group_by in ("chain", "coin"):
                    x["venues"] = list(dict.fromkeys(r["venue"] for r in sorted(v, key=lambda r: -(r["vol"] or 0))))[:6]
            out.append(x)
        f = {"volume": "day_volume_usd", "open_positions": "open_positions_usd", "funding": "funding_pct_year", "fee": "taker_fee_pct", "markets": "markets"}[sort]
        out.sort(key=lambda x: x.get(f) if x.get(f) is not None else float("-inf"), reverse=not smallest_first)
        top = out[0]
        name = top.get(group_by) or f"{top.get('coin')} on {top.get('venue')}"
        what = " and ".join(kinds) if kinds else "futures"
        return dict(answer=f"{len(rows):,} {what} markets match, trading {money(total)} in the last day. First by {sort.replace('_', ' ')}: {name} ({money(top['day_volume_usd'])}, {top['share_of_volume_pct']}% of it).", rows=out[:limit], groups=len(out), total_day_volume_usd=round(total),
                    missing="Binance and Aster don't publish open positions in their whole lists, so those are blank there. Volume is what each venue reports about itself.", how="Every futures market on 19 venue feeds, last 24 hours. Kinds come from the exchanges' own labels.", **self._frame("prices", "kinds"))

    # ---------------------------------------------------------------- look back
    def history(self, kinds=None, coins=None, venues=None, where="all", group_by="venue", days=60, limit=12):
        from .answers import Ask, r as rnd
        if group_by not in ("venue", "chain", "coin"):
            raise Ask("group_by must be venue, chain or coin.")
        days = int(self._num(days, "days", 2, 90, 60))
        limit = int(self._num(limit, "limit", 1, 40, 12))
        self.m.need("prices", "kinds")
        rows = self._rows(kinds, None, venues, where, Ask)
        without = sorted({r["venue"] for r in rows if r["venue"] not in src.CANDLES})
        rows = [r for r in rows if r["venue"] in src.CANDLES]
        if coins:                               # filter only after choosing the set, so the servers still see the same requests
            coins = {src.coin(c)[0] for c in coins}
        by = {}
        for r in rows:
            by.setdefault(r["venue"], []).append(r)
        pick, covered = [], {}
        for v, l in by.items():
            l.sort(key=lambda r: -(r["vol"] or 0))
            take = l[:{"Hyperliquid entropy.io": 6, "Hyperliquid paragon": 3}.get(v, 25)]      # Hyperliquid's request budget is shared by all its venues
            pick += take
            covered[v] = sum(r["vol"] or 0 for r in take) / (sum(r["vol"] or 0 for r in l) or 1)
        if not pick:
            raise Ask("No market with a price history matches that." + (f" {', '.join(without)} gives none away." if without else ""))
        D = self.m.daily_volume(pick, days)
        now = int(self.m.clock() // 86400)
        half = now - days // 2
        G = {}
        for r in pick:
            h = D.get((r["venue"], r["sym"]))
            if h is None or coins and r["coin"] not in coins:
                continue
            k = {"venue": r["venue"], "chain": self._chain_name(r["venue"]), "coin": r["coin"]}[group_by]
            g = G.setdefault(k, dict(day={}, markets=0, venues=set()))
            g["markets"] += 1
            g["venues"].add(r["venue"])
            for d, x in h.items():
                g["day"][d] = g["day"].get(d, 0) + x
        if not G:
            raise Ask("Those coins are not among the busiest markets I keep history for. Drop the coins filter to see what is.")
        tot = sum(sum(g["day"].values()) for g in G.values()) or 1
        out = []
        for k, g in G.items():
            v = [g["day"].get(d, 0) for d in range(now - days, now)]
            a, b = v[:len(v) // 2], v[len(v) // 2:]
            first, last = sum(a) / len(a), sum(b) / len(b)
            out.append({group_by: k, "total_usd": round(sum(v)), "average_day_usd": round(sum(v) / days), "share_pct": rnd(sum(v) / tot * 100, 1), "quietest_day_usd": round(min(v)), "last_7_days_average_usd": round(sum(v[-7:]) / 7),
                        "second_half_against_first": rnd(last / first - 1, 2) if first > 0 else None, "days_with_trades": sum(x > 0 for x in v), "markets_counted": g["markets"], **({"venues": sorted(g["venues"])} if group_by != "venue" else {})})
        out.sort(key=lambda x: -x["total_usd"])
        t = out[0]
        res = dict(answer=f"Over the last {days} full days {t[group_by]} traded the most: {money(t['average_day_usd'])} a day, {t['share_pct']}% of what I counted.", days=days, rows=out[:limit],
                   counted="The 25 busiest markets on each venue (6 on entropy.io, 3 on paragon), chosen by today's volume. Share of today's volume they cover: " + ", ".join(f"{v} {c:.0%}" for v, c in sorted(covered.items(), key=lambda z: -z[1])[:12]) + ". Markets that were busy earlier but quiet today are missed.",
                   limits="This is past trading volume, not past depth: nobody publishes old order books for free. Use 'depth' for how deep the books are now.")
        if where != "exchange":
            o = self.m.f.get(src.LLAMA["oi"], ttl=3000, max_stale=86400)
            try:
                res["other_on_chain_venues_open_positions"] = [dict(venue=p["name"], chain=src.OTHERS[p["name"]], now_usd=round(p["total24h"] or 0), month_average_usd=round((p.get("total30d") or 0) / 30)) for p in o.data["protocols"] if p["name"] in src.OTHERS]
                res["about_those"] = "I can't split these by kind, so the figures cover everything they list, not only what you asked about. From DefiLlama."
            except (TypeError, KeyError):
                pass
        res.update(self._frame("prices", "kinds"))
        res["could_not_read"] = (self.m.problems.get("history_days") or [])[:8]
        if without:
            res["no_history_for"] = without     # they trade this, but publish no past volume
        return res

    # ---------------------------------------------------------------- depth side by side
    def depth(self, kinds=None, coins=None, venues=None, where="all", price_move_pct=0.1, limit=14):
        from .answers import Ask, r as rnd
        kinds = [str(k).lower() for k in kinds or ["crypto"]]
        move = self._num(price_move_pct, "price_move_pct", 0.005, 5, 0.1) * 100
        stocks = any(k != "crypto" for k in kinds)
        self.m.need("prices", "kinds", "stock_books" if stocks else "books")
        ok = {(r["venue"], r["coin"]) for r in self._rows(kinds, coins, venues, where, Ask)}
        B = {k: b for k, b in self.m.g("stock_books" if stocks else "books").items() if k in ok}
        if not B:
            raise Ask("I have no order books for that. I read books for a fixed set: " + ", ".join(src.STOCK_SET if stocks else src.BASKET) + ".")
        room = {}
        for (v, c), b in B.items():
            # fees are taken out here: this measures the book itself
            lim = move + b["fee"]
            room[(v, c)] = min(max_size(b["buy"], b["mid"], "buy", lim)[0], max_size(b["sell"], b["mid"], "sell", lim)[0])
        V, lost = {}, {}
        for (v, c), x in room.items():
            V.setdefault(v, {})[c] = x
        for v, c in ok:
            if v in src.BOOKS and c in (src.STOCK_SET if stocks else self.m.basket()) and (v, c) not in room:
                lost.setdefault(v, []).append(c)
        out = [dict(venue=v, chain=self._chain_name(v), middle_market_usd=round(st.median(x.values())), all_together_usd=round(sum(x.values())), books_read=len(x), books_missing=sorted(lost.get(v, [])), deepest_on=sum(all(x[c] >= room.get((w, c), 0) for w in V) for c in x), taker_fee_pct=rnd(st.median(B[(v, c)]["fee"] for c in x) / 100, 4), by_coin={c: round(z) for c, z in sorted(x.items(), key=lambda q: -q[1])[:8]}) for v, x in V.items()]
        out.sort(key=lambda x: -x["all_together_usd"])
        t = out[0]
        hour = self.m.clock() % 86400 / 3600
        day = int(self.m.clock() // 86400 + 4) % 7          # 0 is Sunday
        shut = stocks and (day in (0, 6) or not 14.5 <= hour < 21)
        gone, tried = sum(map(len, lost.values())), len(room) + sum(map(len, lost.values()))
        res = dict(answer=(f"INCOMPLETE: {gone} of {tried} order books did not load, so compare with care. " if gone > 0.1 * tried or any(len(lost.get(x["venue"], [])) > 2 for x in out[:3]) else "") + f"{t['venue']} has the deepest books right now: {money(t['all_together_usd'])} across {t['books_read']} markets before the price moves {move / 100:g}%, and it is the deepest on {t['deepest_on']} of them.", price_move_pct=move / 100, rows=out[:limit], markets_compared=sorted({c for _, c in room}),
                   how="For each market: the smaller of how much you could buy or sell at once before the average price is that far from the middle, fees left out. Same fixed set of markets on every venue.", limits="This is one moment. Books change through the day." + (" US stock markets are closed right now, when stock books are usually thinner." if shut else ""), **self._frame("prices", "stock_books" if stocks else "books"))
        return res
