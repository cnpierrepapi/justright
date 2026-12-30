"""The tool's own diary, on this machine only: what it said, and later, whether that was right."""
import json, pathlib, sqlite3, threading, time


class Diary:
    def __init__(self, path):
        self.lock = threading.Lock()
        if str(path) != ":memory:":
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
        with self.lock, self.db:
            self.db.executescript("""
            create table if not exists said(id integer primary key, at real, kind text, coin text, side text, usd real, days real, pick text, against text, facts text, auto integer, result text);
            create unique index if not exists once_a_day on said(kind, coin, side, days, cast(at / 86400 as integer)) where auto = 1;
            create table if not exists funding(venue text, coin text, day integer, rate real, primary key(venue, coin, day));
            create table if not exists gaps(name text primary key, first real, last real);
            create table if not exists seen(venue text, coin text, hour integer, rate real, primary key(venue, coin, hour));""")

    def say(self, kind, coin, side, usd, days, pick, against, facts, auto=0, at=None):
        with self.lock, self.db:
            self.db.execute("insert or ignore into said(at,kind,coin,side,usd,days,pick,against,facts,auto) values(?,?,?,?,?,?,?,?,?,?)", (at or time.time(), kind, coin, side, usd, days, pick, against, json.dumps(facts), auto))

    def save_funding(self, rows):
        with self.lock, self.db:
            self.db.executemany("insert or replace into funding values(?,?,?,?)", rows)

    def gap(self, name, now):
        """When this price gap was first seen. Forgotten if it was not there for six hours."""
        with self.lock, self.db:
            r = self.db.execute("select first, last from gaps where name=?", (name,)).fetchone()
            first = r[0] if r and now - r[1] < 6 * 3600 else now
            self.db.execute("insert or replace into gaps values(?,?,?)", (name, first, now))
        return first

    def save_seen(self, rows):
        with self.lock, self.db:
            self.db.executemany("insert or replace into seen values(?,?,?,?)", rows)

    def paid(self, venue, coin, start, end):
        """Average funding really charged between two moments, % a year. None if we did not see enough of it."""
        a, b = int(start // 86400) + 1, int(end // 86400)
        with self.lock:
            r = [x[0] for x in self.db.execute("select rate from funding where venue=? and coin=? and day>=? and day<?", (venue, coin, a, b))]
            if b > a and len(r) >= 0.8 * (b - a):
                return sum(r) / len(r)
            h = [x[0] for x in self.db.execute("select rate from seen where venue=? and coin=? and hour>=? and hour<?", (venue, coin, int(start // 3600), int(end // 3600)))]
        return sum(h) / len(h) if len(h) >= 0.6 * (end - start) / 3600 else None

    def settle(self, now=None, worst=None):
        """Score every call whose time is up. worst(coin, side, start, end) -> biggest move against that side."""
        now, n = now or time.time(), 0
        with self.lock:
            due = list(self.db.execute("select id,at,kind,coin,side,usd,days,pick,against,facts from said where result is null and at + days * 86400 < ?", (now,)))
        for i, at, kind, c, side, usd, days, pick, other, facts in due:
            f, end, res = json.loads(facts), at + days * 86400, None
            if kind == "where":
                a, b = self.paid(pick, c, at, end), self.paid(other, c, at, end)
                if a is not None and b is not None:
                    s = 1 if side == "long" else -1
                    cost = lambda x, fixed: s * x / 100 * days / 365 * 1e4 + fixed
                    res = dict(pick_bps=round(cost(a, f["pick_trade_bps"]), 2), other_bps=round(cost(b, f["other_trade_bps"]), 2))
                    res["saved_bps"] = round(res["other_bps"] - res["pick_bps"], 2)
            elif kind == "dip" and worst:
                w = worst(c, side, at, end)
                if w is not None:
                    res = dict(touched=bool(w >= f["drop"]), said=f["chance"])
            if res is None and now > end + 20 * 86400:
                res = dict(skipped="not enough data to score it")
            if res is not None:
                with self.lock, self.db:
                    self.db.execute("update said set result=? where id=?", (json.dumps(res), i))
                n += 1
        return n

    def board(self):
        with self.lock:
            rows = list(self.db.execute("select kind,auto,result from said"))
        w = [json.loads(r) for k, _, r in rows if k == "where" and r and "saved_bps" in r]
        d = [json.loads(r) for k, _, r in rows if k == "dip" and r and "touched" in r]
        out = dict(calls_saved=len(rows), waiting=sum(r is None for *_, r in rows), could_not_score=sum(bool(r and "skipped" in r) for *_, r in rows))
        if w:
            s = [x["saved_bps"] for x in w]
            out["where"] = dict(scored=len(s), average_saving_bps=round(sum(s) / len(s), 2), better=sum(x > 0 for x in s), same=sum(x == 0 for x in s), worse=sum(x < 0 for x in s))
        if d:
            out["dips"] = dict(scored=len(d), we_said=round(sum(x["said"] for x in d) / len(d), 3), happened=round(sum(x["touched"] for x in d) / len(d), 3))
        return out
