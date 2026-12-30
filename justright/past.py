"""The tool's own record of the markets, kept on this machine: one reading an hour, from the day it was first left running.

Past order book depth is not given away by anyone, so the only way to know later is to write it down now.
"""
import calendar, sqlite3, threading, time
from .ladder import max_size
from .pools import MAIN

FULL, THIN = 60 * 24, 4                         # after 60 days only every fourth hour of books and futures is kept, or the file would grow by about 900 MB a year
DEEP = (10, 50)                                 # depth is saved for these average costs, in hundredths of a percent


class Past:
    def __init__(self, path, clock=time.time):
        self.clock, self.lock = clock, threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        with self.lock, self.db:
            self.db.executescript("""
            create table if not exists hours(hour integer primary key, at real, complete real);
            create table if not exists names(id integer primary key, name text unique);
            create table if not exists book(hour integer, place integer, coin integer, price real, spread_bps real, buy10 real, sell10 real, buy50 real, sell50 real, primary key(hour, place, coin)) without rowid;
            create table if not exists perp(hour integer, place integer, coin integer, price real, funding real, open_usd real, day_usd real, primary key(hour, place, coin)) without rowid;
            create table if not exists qwap(hour integer, pool integer, price real, off_pct real, pool_usd real, trades integer, bought real, sold real, wallets integer, primary key(hour, pool)) without rowid;
            create table if not exists gas(hour integer, place integer, swap_usd real, primary key(hour, place)) without rowid;""")
        self.ids = {n: i for i, n in self.db.execute("select id, name from names")}

    def _id(self, n):
        if n not in self.ids:
            self.ids[n] = self.db.execute("insert into names(name) values(?)", (n,)).lastrowid
        return self.ids[n]

    def has(self, hour):
        with self.lock:
            return self.db.execute("select 1 from hours where hour=?", (hour,)).fetchone() is not None

    def snap(self, a):
        """Write down this hour, once. -> share of places that answered, or None if too much was missing to be worth keeping."""
        hour, m = int(self.clock() // 3600), a.m
        if self.has(hour):
            return None
        m.need("prices", "books", "stock_books", "pools", "gas", "qwap", "qwap_flow")
        got, want = (sum(z) for z in zip(*(m.coverage(c)[:2] for c in m.basket())))
        share = got / want if want else 0
        if share < 0.6:
            return None
        g = lambda v, n=5: None if v is None else float(f"{v:.{n}g}")
        books = []
        for (v, c), b in m.every_book().items():
            fee = 1 + b["fee"] / 1e4, 1 - b["fee"] / 1e4
            d = [g(max_size(b[s], b["mid"], s, x)[0], 4) for x in DEEP for s in ("buy", "sell")]
            books.append((v, c, g(b["mid"], 7), g((b["buy"][0][0] / fee[0] / (b["sell"][0][0] / fee[1]) - 1) * 1e4, 3), *d))
        for n in m.reg["chains"]:
            at = m.pool_time(n)
            for c in m.basket():
                p, l = m.price_at(c, at), {s: m.chain_ladders(c, n, s).get("direct") for s in ("buy", "sell")}
                if p and l["buy"] and l["sell"]:
                    d = [g(max_size([(x, y) for x, y, _ in l[s]], p, s, x_)[0], 4) for x_ in DEEP for s in ("buy", "sell")]
                    books.append((n, c, g(p, 7), None, *d))
        P = m.g("prices")["perps"]
        keep = set(m.basket())
        perps = [(v, c, g(x["mark"], 7), g(x["funding"], 4), g(x["oi"], 4), g(x["vol"], 4)) for (v, c), x in P.items() if c in keep or (x["vol"] or 0) > 5e6]
        q = []
        try:
            q = [(x["pool"], x["price_here"], x["off_by_pct"], x["pool_usd"], *(x.get("last_hour", {}).get(k) for k in ("trades", "bought_usd", "sold_usd", "wallets"))) for x in a.qwap(top=20)["pools"] if x["pool_usd"] > 1000]
        except a.Ask:
            pass                                # QMS is a testnet and may be away: the rest is still worth keeping
        with self.lock, self.db:
            if self.db.execute("select 1 from hours where hour=?", (hour,)).fetchone():
                return None                     # another copy wrote it first
            self.db.execute("insert into hours values(?,?,?)", (hour, self.clock(), round(share, 3)))
            self.db.executemany("insert or ignore into book values(?,?,?,?,?,?,?,?,?)", [(hour, self._id(r[0]), self._id(r[1]), *r[2:]) for r in books])
            self.db.executemany("insert or ignore into perp values(?,?,?,?,?,?,?)", [(hour, self._id(r[0]), self._id(r[1]), *r[2:]) for r in perps])
            self.db.executemany("insert or ignore into qwap values(?,?,?,?,?,?,?,?,?)", [(hour, self._id(r[0]), *r[1:]) for r in q])
            self.db.executemany("insert or ignore into gas values(?,?,?)", [(hour, self._id(n), g(x["swap_usd"], 4)) for n, x in m.g("gas").items()])
        return share

    def thin(self):
        old = int(self.clock() // 3600) - FULL
        with self.lock, self.db:
            for t in ("book", "perp"):
                self.db.execute(f"delete from {t} where hour < ? and hour % ? != 0", (old, THIN))

    def span(self):
        with self.lock:
            return self.db.execute("select min(hour), max(hour), count(*) from hours").fetchone()

    def rows(self, table, cols, a, b, place=None, coin=None):
        n = "pool" if table == "qwap" else "place"
        q, v = f"select t.hour, p.name, {', '.join('t.' + c for c in cols)}" + ("" if table in ("qwap", "gas") else ", c.name") + f" from {table} t join names p on p.id = t.{n}", [a, b]
        if table not in ("qwap", "gas"):
            q += " join names c on c.id = t.coin"
        q += " where t.hour >= ? and t.hour < ?"
        if place:
            q, v = q + " and lower(p.name) like ?", v + [f"%{place.lower()}%"]
        if coin and table not in ("qwap", "gas"):
            q, v = q + " and c.name = ?", v + [coin]
        with self.lock:
            return self.db.execute(q, v).fetchall()


day = lambda h: time.strftime("%Y-%m-%d", time.gmtime(h * 3600))
middle = lambda v: (lambda s: None if not s else s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2)(sorted(x for x in v if x is not None))
TABLES = dict(depth=("book", ["buy10", "sell10", "buy50", "sell50", "spread_bps"]), price=("perp", ["price"]), funding=("perp", ["funding"]), open_positions=("perp", ["open_usd"]), volume=("perp", ["day_usd"]), qwap=("qwap", ["price", "off_pct", "pool_usd", "trades", "bought", "sold", "wallets"]), gas=("gas", ["swap_usd"]))


class Lookback:
    """Mixed into Answers. self.p is the record, or None when nothing keeps one."""
    p = None

    def past(self, what, coin=None, place=None, day_utc=None, days=30, limit=12):
        table, cols = TABLES[what]
        if not self.p:
            raise self.Ask("No record is kept here yet. Start the tool once with 'justright start' and leave it running: it writes down one reading an hour.")
        lo, hi, n = self.p.span()
        if not n:
            raise self.Ask("The record is still empty. The first reading is written within a few minutes of starting, then one an hour.")
        if table in ("book", "perp"):
            self.m.need("prices")
            if not coin:
                raise self.Ask(f"'{what}' needs a coin, for example ETH.")
            coin = self._coin(coin, dollars=True)
        since = f"This record starts {time.strftime('%d %b %Y, %H:%M UTC', time.gmtime(lo * 3600))} and holds {n} hourly reading{'' if n == 1 else 's'}"
        now = int(self.p.clock() // 3600)
        if day_utc:
            try:
                a = calendar.timegm(time.strptime(str(day_utc)[:10], "%Y-%m-%d")) // 3600
            except ValueError:
                raise self.Ask("'day_utc' must look like 2026-12-30.") from None
            b = a + 24
            if b <= lo:
                raise self.Ask(f"{since}, so {day_utc} is before anything I saw, and nobody else gives past depth away free." + (" For past volume ask 'history', which goes back 90 days." if what in ("depth", "volume") else ""))
        else:
            a, b = now - int(self._num(days, "days", 1, 3650, 30)) * 24, now + 1
        R = self.p.rows(table, cols, a, b, place, coin)
        if not R:
            raise self.Ask(f"{since}, but nothing matches that. " + ("Depth is kept for the fixed set of big coins and well-known stocks only." if what == "depth" else "Check the place and the coin."))
        by = {}
        for r in R:
            by.setdefault(r[1], {}).setdefault(day(r[0]), []).append(r[2:2 + len(cols)])
        out = []
        for name, ds in by.items():
            t = [dict(day=d, readings=len(v), **{c: None if (z := middle([x[i] for x in v])) is None else float(f"{z:.5g}") for i, c in enumerate(cols)}) for d, v in sorted(ds.items())]
            k = cols[0]
            seen = [x[k] for x in t if x[k] is not None]
            out.append(dict(place=name, first=seen[0] if seen else None, last=seen[-1] if seen else None, change_pct=round((seen[-1] / seen[0] - 1) * 100, 1) if len(seen) > 1 and seen[0] and what not in ("funding",) else None, days=t[-31:]))
        out.sort(key=lambda x: -abs(x["last"] or 0))
        hours = {r[0] for r in R}
        label = dict(depth="dollars you could buy for under 0.1%", price="price", funding="holding cost, % a year", open_positions="open positions in dollars", volume="dollars traded a day", qwap="price in dollars", gas="cost of a swap in dollars")[what]
        top = out[0]
        lead = f"{what.replace('_', ' ').capitalize()}" + (f" of {coin}" if coin and table != "qwap" else "") + f", {day(min(hours))}" + (f" to {day(max(hours))}" if day(min(hours)) != day(max(hours)) else "") + f": {top['place']} is highest at {top['last']:,.{0 if abs(top['last'] or 0) >= 1000 else 4}{'f' if abs(top['last'] or 0) >= 1000 else 'g'}} ({label})" + (f", {top['change_pct']:+.0f}% over the period." if top["change_pct"] is not None else ".")
        return dict(answer=f"{lead} {since}.", rows=[dict(place=x["place"], first=x["first"], last=x["last"], change_pct=x["change_pct"], days_seen=len(x["days"])) for x in out[:limit]], by_day={x["place"]: x["days"] for x in out[:limit]}, readings_used=len(hours), hours_missing=sum(1 for h in range(min(hours), min(max(hours), now) + 1) if h not in hours and (table in ("qwap", "gas") or h >= now - FULL or h % THIN == 0)), record_starts=day(lo),
                    how="Each day is the middle of that day's hourly readings on this machine. Hours when the machine was off are missing, not guessed. Books and futures older than 60 days are kept for every fourth hour.")
