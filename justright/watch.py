"""'Tell me when': things an agent asked to be told about. Kept in a small file on this machine and checked while the tool is running:
once a minute, or every five minutes for the ones that need every order book and pool (HEAVY).

A watch reads one number from one of the ordinary answers and waits for it to go above or below a line. It goes off once, when the
line is crossed, and is ready again only after the number has gone back to the other side.
"""
import json, sqlite3, threading, time

WHAT = {
    "price": "Fair price of 'coin' in dollars",
    "funding": "What longs pay to hold 'coin' on 'place', % a year (negative: shorts pay)",
    "swap_cost": "Cheapest cost right now of turning 'coin' into 'paid_in' at 'usd' size, in hundredths of a percent",
    "position_cost": "Cheapest cost of a 'side' (long or short) position in 'coin' of 'usd' for a week, in hundredths of a percent",
    "room": "Dollars of 'coin' the deepest place can take for under 0.1% ('side' buy or sell)",
    "arbitrage": "Dollars the best price gap pays after every cost, at 'usd' size (0 when none pays)",
    "lend_rate": "Best yearly rate for lending 'coin', %",
    "qwap_gap": "How far 'coin' is off its fair price in its QWAP pool with 'paid_in', % (negative: cheap)",
    "qwap_cost": "Cost of turning 'coin' into 'paid_in' on QWAP at 'usd' size, in hundredths of a percent",
}
NEEDS = dict(price=("coin",), funding=("coin", "place"), swap_cost=("coin", "paid_in"), position_cost=("coin", "side"), room=("coin", "side"), arbitrage=(), lend_rate=("coin",), qwap_gap=("coin",), qwap_cost=("coin", "paid_in"))
FIELDS = ("coin", "paid_in", "place", "side", "usd")
MOST, DAYS = 50, 30
HEAVY = {"swap_cost", "position_cost", "room", "arbitrage"}


def reading(a, w):
    """The number this watch is about, and a few words on where it came from. Raises Ask when the question itself is wrong."""
    k, c, usd = w["what"], w.get("coin"), w.get("usd")
    if k == "price":
        a.m.need("prices")
        return a.m.price(a._coin(c, dollars=True)), "fair price"
    if k == "funding":
        a.m.need("prices")
        c, rows = a._coin(c), {v.lower(): (v, x) for (v, s), x in a.m.g("prices")["perps"].items() if s == a._coin(c)}
        if w["place"].lower() not in rows:
            raise a.Ask(f"I don't see {c} futures on '{w['place'][:40]}'. Places with it: {', '.join(v for v, _ in rows.values())}.")
        v, x = rows[w["place"].lower()]
        return x["funding"], v
    if k == "swap_cost":
        r = a.swap(c, w["paid_in"], usd or 1000, rank="cheapest")
        b = (r.get("options") or r.get("places") or [{}])[0]
        v = b.get("cost_bps")
        return (b["cost_pct"] * 100 if v is None and b.get("cost_pct") is not None else v), b.get("place", "")
    if k == "position_cost":
        b = a.where(c, w["side"], usd or 1000).get("best") or {}
        return b.get("cost_bps"), b.get("place", "")
    if k == "room":
        b = max(a.size(c, w["side"]).get("places") or [{}], key=lambda x: x.get("just_right_usd") or 0)
        return b.get("just_right_usd"), b.get("place", "")
    if k == "arbitrage":
        g = [x for x in a.arbitrage(c, usd or 5000).get("price_gaps") or [] if x.get("real")]
        b = max(g, key=lambda x: x.get("after_bridge_usd") or 0, default=None)
        return (max(0.0, b.get("after_bridge_usd") or 0), f"{b['coin']}: buy {b['buy']}, sell {b['sell']}") if b else (0.0, "none pays")
    if k == "lend_rate":
        b = (a.rates(c).get("earn") or [{}])[0]
        return b.get("pct_year"), f"{b.get('where', '')} on {b.get('chain', '')}"
    if k == "qwap_gap":
        r = a.qwap_book(c, w.get("paid_in") or "USDC")
        return r["off_by_pct"], f"{r['coin']}/{r['paid_in']} at ${r['price_now']}"
    r = a.qwap_route(c, w["paid_in"], usd or 100)
    return r["cost_bps"], r["route"]


class Watches:
    def __init__(self, path, clock=time.time):
        self.clock, self.lock, self.bell = clock, threading.Lock(), threading.Condition()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        with self.lock, self.db:
            self.db.executescript("""
            create table if not exists watches(id integer primary key autoincrement, made real, ends real, spec text, line real, above integer, note text, last real, last_at real, on_side integer, trouble text);
            create table if not exists alerts(id integer primary key autoincrement, watch integer, at real, value real, about text);""")

    def _rows(self, q, *v):
        with self.lock:
            c = self.db.execute(q, v)
            n = [d[0] for d in c.description]
            return [dict(zip(n, r)) for r in c]

    def add(self, spec, line, above, days, note, first):
        now = self.clock()
        with self.lock, self.db:
            if self.db.execute("select count(*) from watches where ends > ?", (now,)).fetchone()[0] >= MOST:
                return None
            on = first is not None and (first > line if above else first < line)
            return self.db.execute("insert into watches(made,ends,spec,line,above,note,last,last_at,on_side) values(?,?,?,?,?,?,?,?,?)", (now, now + days * 86400, json.dumps(spec), line, int(above), note, first, now, int(on))).lastrowid

    def drop(self, i):
        with self.lock, self.db:
            return self.db.execute("delete from watches where id=?", (i,)).rowcount

    def live(self):
        return [dict(w, spec=json.loads(w["spec"])) for w in self._rows("select * from watches where ends > ? order by id", self.clock())]

    def check(self, answers, heavy=None):
        """Read the live watches once: all of them, or only the heavy or the light ones. -> how many went off"""
        n, seen = 0, {}
        for w in self.live():
            if heavy is not None and heavy != (w["spec"]["what"] in HEAVY):
                continue
            key = json.dumps(w["spec"], sort_keys=True)
            if key not in seen:
                try:
                    v, about = reading(answers, w["spec"])
                    seen[key] = (v, about, None if v is not None else "no number this time")
                except Exception as e:
                    seen[key] = (None, "", str(e)[:160] if isinstance(e, answers.Ask) else type(e).__name__)
            v, about, bad = seen[key]
            now = self.clock()
            if v is None:
                with self.lock, self.db:
                    self.db.execute("update watches set trouble=? where id=?", (bad, w["id"]))
                continue
            on = v > w["line"] if w["above"] else v < w["line"]
            with self.lock, self.db:
                self.db.execute("update watches set last=?, last_at=?, on_side=?, trouble=null where id=?", (v, now, int(on), w["id"]))
                if on and not w["on_side"]:
                    self.db.execute("insert into alerts(watch,at,value,about) values(?,?,?,?)", (w["id"], now, v, about))
                    n += 1
        if n:
            with self.bell:
                self.bell.notify_all()
        return n

    def since(self, i, limit=50):
        return self._rows("select a.id, a.watch, a.at, a.value, a.about, w.spec, w.note, w.line, w.above from alerts a left join watches w on w.id = a.watch where a.id > ? order by a.id limit ?", i, limit)

    def wait(self, i, seconds):
        """New alerts after number i, waiting up to this long for one."""
        end = time.monotonic() + seconds
        while True:
            r = self.since(i)
            left = end - time.monotonic()
            if r or left <= 0:
                return r
            with self.bell:
                self.bell.wait(min(left, 2))

    def tidy(self):
        with self.lock, self.db:
            self.db.execute("delete from alerts where at < ?", (self.clock() - 90 * 86400,))
            self.db.execute("delete from watches where ends < ?", (self.clock() - 30 * 86400,))


def words(spec, line, above):
    bits = [spec["what"].replace("_", " ")] + [f"${spec[k]:,.10g}" if k == "usd" else str(spec[k]) for k in FIELDS if spec.get(k) not in (None, "")]
    return " ".join(bits) + (" above " if above else " below ") + f"{line:,.10g}"


class Watching:
    """Mixed into Answers. self.w is None when nothing on this machine is running to do the checking."""
    w = None
    LATER = "Watching needs the tool to keep running. Start it once with 'justright start' and ask again."

    def watch(self, what, above=None, below=None, coin=None, paid_in=None, place=None, side=None, usd=None, days=7, note=None):
        if not self.w:
            raise self.Ask(self.LATER)
        if (above is None) == (below is None):
            raise self.Ask("Give one line to wait for: 'above' or 'below', not both.")
        given = dict(coin=coin, paid_in=paid_in, place=place, side=side)
        miss = [k for k in NEEDS[what] if not given[k]]
        if miss:
            raise self.Ask(f"'{what}' also needs: {', '.join(miss)}. It means: {WHAT[what]}.")
        if side and side not in (("long", "short") if what == "position_cost" else ("buy", "sell")):
            raise self.Ask("For 'position_cost' the side is long or short; for 'room' it is buy or sell.")
        days, line = self._num(days, "days", 0.01, DAYS, 7), float(above if above is not None else below)
        spec = {k: v for k, v in dict(what=what, coin=coin, paid_in=paid_in, place=place, side=side, usd=self._num(usd, "usd", 0.01, 1e8) if usd is not None else None).items() if v not in (None, "")}
        now, about = reading(self, spec)             # also proves the question makes sense
        up = above is not None
        i = self.w.add(spec, line, up, days, str(note or "")[:200], now)
        if not i:
            raise self.Ask(f"There are already {MOST} live watches. Remove one with 'unwatch' first.")
        there = now is not None and (now > line if up else now < line)
        return dict(answer=f"Watching {words(spec, line, up)} for {days:g} days. It is {'not readable' if now is None else f'{now:,.6g}'} now{f' ({about})' if about else ''}." + (" That is already past your line, so it goes off the next time it comes back and crosses again." if there else ""), watch=i, now=now, how=f"Checked about {'every five minutes, because it needs every order book and pool,' if what in HEAVY else 'once a minute'} while the tool runs on this machine. Ask 'alerts' to hear about it; 'wait_seconds' makes that call wait for the next one.")

    def alerts(self, after=0, wait_seconds=0):
        if not self.w:
            raise self.Ask(self.LATER)
        got = self.w.wait(int(after), min(max(float(wait_seconds), 0), 50))
        now, live = self.w.clock(), self.w.live()
        rows = [dict(alert=x["id"], watch=x["watch"], minutes_ago=round((now - x["at"]) / 60, 1), value=float(f"{x['value']:.8g}"), what=words(json.loads(x["spec"]), x["line"], x["above"]) if x["spec"] else "a watch that was removed", about=x["about"], note=x["note"] or None) for x in got]
        return dict(answer=(f"{len(rows)} alert{'s' if len(rows) != 1 else ''}. Latest: {rows[-1]['what']}, it was {rows[-1]['value']:,.6g}." if rows else "Nothing has gone off" + (" since then" if after else "") + ".") + f" {len(live)} live watch{'es' if len(live) != 1 else ''}.", alerts=rows, next_after=rows[-1]["alert"] if rows else int(after),
                    watches=[dict(watch=w["id"], what=words(w["spec"], w["line"], w["above"]), now=w["last"], checked_seconds_ago=round(now - w["last_at"]) if w["last_at"] else None, days_left=round((w["ends"] - now) / 86400, 1), trouble=w["trouble"], note=w["note"] or None) for w in live])

    def unwatch(self, watch):
        if not self.w:
            raise self.Ask(self.LATER)
        if not self.w.drop(int(watch)):
            raise self.Ask(f"There is no watch number {int(watch)}. Ask 'alerts' to see the list.")
        return dict(answer=f"Watch {int(watch)} is gone.")
