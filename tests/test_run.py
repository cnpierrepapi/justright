"""The always-on copy: who may talk to it, how agents connect, watches, the hourly record and the background loop."""
import http.client, io, json, threading, time
import pytest
from justright import run as R
from justright.answers import Answers, Ask
from justright.past import Past
from justright.server import tool_list
from justright.watch import NEEDS, WHAT, Watches, reading
from test_qwap import Fixed, pools
from test_server import M

KEY = "k" * 40


class Fake(Answers):
    def __init__(self):
        super().__init__(Fixed(pools(gap=-.3)))
        self.seen = []

    def swap(self, sell="USDC", buy="USDT", usd=None, **k):
        self.seen.append((sell, buy, usd))
        if sell == "BOOM":
            raise RuntimeError("secret path C:/x")
        return dict(answer=f"{sell} to {buy}")


@pytest.fixture
def door():
    d = R.Door(0, KEY, Fake())
    threading.Thread(target=d.serve_forever, kwargs=dict(poll_interval=.02), daemon=True).start()
    yield d
    d.shutdown()
    d.server_close()


def ask(d, method, path, body=None, key=KEY, **head):
    c = http.client.HTTPConnection("127.0.0.1", d.port, timeout=5)
    h = {"authorization": f"Bearer {key}"} if key else {}
    if body is not None:
        h["content-type"] = "application/json"
    h.update({k.replace("_", "-"): v for k, v in head.items()})
    c.request(method, path, json.dumps(body) if isinstance(body, dict) else body, {k: v for k, v in h.items() if v is not None})
    r = c.getresponse()
    b = r.read()
    c.close()
    return r.status, json.loads(b) if b and "json" in r.getheader("content-type", "") else b, r


Q = dict(tool="swap", args=dict(sell="USDC", buy="USDT"))


def test_it_listens_on_this_machine_only(door):
    assert door.server_address[0] == "127.0.0.1"


def test_starting_never_waits_for_a_name_lookup(monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getfqdn", lambda *a: pytest.fail("this can take half a minute on a Mac"))
    d = R.Door(0, KEY, Fake())
    assert d.port == d.server_port > 0
    d.server_close()


@pytest.mark.parametrize("bad", [dict(key=None), dict(key="wrong"), dict(key=""), dict(key="é" * 9), dict(host="evil.com"), dict(host="127.0.0.1.evil.com:80"), dict(origin="https://evil.com"), dict(origin="null"), dict(origin="http://127.0.0.1:1")], ids=str)
@pytest.mark.parametrize("path", ["/ask", "/mcp", "/rpc", "/stop", "/ticket"])
def test_strangers_get_nothing(door, path, bad):
    if bad.get("key") == "é" * 9:
        bad = dict(key=None, authorization=("Bearer " + "é" * 9).encode("latin-1"))
    code, b, _ = ask(door, "POST", path, Q, **bad)
    assert code in (401, 403) and door.a.seen == [] and KEY not in str(b)
    assert ask(door, "GET", "/status")[0] == 200           # and it is still up


def test_a_web_page_cannot_reach_it_with_a_plain_form(door):
    # a form on some web page can send text to this address, with the browser's cookie but its own origin and type
    assert ask(door, "POST", "/ask", json.dumps(Q), key=None, cookie=f"jr{door.port}={KEY}", content_type="text/plain")[0] == 415
    assert ask(door, "POST", "/ask", json.dumps(Q), key=None, cookie=f"jr{door.port}={KEY}", origin="https://evil.com")[0] == 403
    assert door.a.seen == []


def test_questions_are_answered_and_mistakes_explained(door):
    assert ask(door, "POST", "/ask", Q)[:2] == (200, dict(answer="USDC to USDT"))
    assert "error" in ask(door, "POST", "/ask", dict(tool="qwap_book", args=dict(coin="PEPE")))[1]
    assert ask(door, "POST", "/ask", dict(tool="__init__"))[0] == 400 and ask(door, "POST", "/ask", "{")[0] == 400 and ask(door, "POST", "/ask", "[]")[0] == 400
    code, b, _ = ask(door, "POST", "/ask", dict(tool="swap", args=dict(sell="BOOM", buy="USDT")))
    assert code == 500 and "secret" not in str(b)


def test_the_browser_gets_in_once_per_link(door):
    t = ask(door, "POST", "/ticket", "{}")[1]["ticket"]
    code, _, r = ask(door, "GET", f"/enter?t={t}", key=None)
    c = r.getheader("set-cookie")
    assert code == 303 and "HttpOnly" in c and "SameSite=Strict" in c and r.getheader("location") == "/"
    assert ask(door, "GET", f"/enter?t={t}", key=None)[0] == 403 and ask(door, "GET", "/enter?t=", key=None)[0] == 403
    assert ask(door, "GET", "/status", key=None, cookie=c.split(";")[0])[0] == 200
    door.tickets["old"] = time.time() - 1
    assert ask(door, "GET", "/enter?t=old", key=None)[0] == 403


def test_oversized_and_unmeasured_bodies_are_refused(door):
    assert ask(door, "POST", "/ask", None, content_length=str(R.BODY + 1))[0] == 413
    assert ask(door, "POST", "/ask", None, content_length="abc")[0] == 411


# ---------------------------------------------------------------- agents over MCP
def msg(method, i=1, meta=True, **p):
    return dict(jsonrpc="2.0", method=method, params=dict(**({"_meta": M} if meta else {}), **p), **({} if i is None else {"id": i}))


def post(d, m, **h):
    h = {**dict(mcp_protocol_version="2026-07-28", mcp_method=m["method"], accept="application/json, text/event-stream"), **({"mcp_name": m["params"]["name"]} if "name" in m["params"] else {}), **h}
    return ask(d, "POST", "/mcp", m, **h)


def test_current_mcp_over_http(door):
    code, b, r = post(door, msg("tools/list"))
    assert code == 200 and len(b["result"]["tools"]) == len(tool_list()) and b["result"]["resultType"] == "complete" and r.getheader("content-type") == "application/json"
    code, b, _ = post(door, msg("tools/call", name="swap", arguments=dict(sell="USDC", buy="USDT")))
    assert code == 200 and b["result"]["structuredContent"]["answer"] == "USDC to USDT"
    assert post(door, msg("server/discover"))[1]["result"]["supportedVersions"]
    code, b, _ = post(door, msg("nope"))
    assert code == 404 and b["error"]["code"] == -32601
    assert ask(door, "GET", "/mcp")[0] == 405


def test_headers_and_body_must_agree(door):
    call = msg("tools/call", name="swap", arguments=dict(sell="A", buy="B"))
    for h in (dict(mcp_name="qwap"), dict(mcp_name=None), dict(mcp_method="tools/list"), dict(mcp_protocol_version="2025-06-18"), dict(mcp_protocol_version=None)):
        code, b, _ = post(door, call, **h)
        assert code == 400 and b["error"]["code"] == -32020, h
    assert door.a.seen == []
    import base64
    assert post(door, call, mcp_name="=?base64?" + base64.b64encode(b"swap").decode() + "?=")[0] == 200


def test_a_version_it_does_not_know_is_refused_with_the_list(door):
    m = msg("tools/list")
    m["params"]["_meta"] = {**M, "io.modelcontextprotocol/protocolVersion": "2031-01-01"}
    code, b, _ = post(door, m, mcp_protocol_version="2031-01-01")
    assert code == 400 and b["error"]["code"] == -32022 and "2026-07-28" in b["error"]["data"]["supported"]


def test_older_apps_still_connect(door):
    code, b, _ = ask(door, "POST", "/mcp", msg("initialize", meta=False, protocolVersion="2025-06-18", capabilities={}, clientInfo={}))
    assert code == 200 and b["result"]["protocolVersion"] == "2025-06-18"
    assert ask(door, "POST", "/mcp", msg("notifications/initialized", None, meta=False), mcp_protocol_version="2025-06-18")[0] == 202
    assert ask(door, "POST", "/mcp", msg("tools/list", meta=False), mcp_protocol_version="2025-06-18")[0] == 200


def test_an_app_that_starts_its_own_copy_is_passed_on(door):
    out, r = io.StringIO(), R.Running(door.port, KEY)
    lines = [json.dumps(msg("initialize", 1, False, protocolVersion="2025-06-18")), json.dumps(msg("notifications/initialized", None, False)), "", json.dumps(msg("tools/call", 7, False, name="swap", arguments=dict(sell="X", buy="Y")))]
    R.pass_on(r, lines, out.write, lambda l: pytest.fail("should not be needed"))
    got = {json.loads(x)["id"]: json.loads(x) for x in out.getvalue().splitlines()}
    assert set(got) == {1, 7} and got[7]["result"]["structuredContent"]["answer"] == "X to Y"


def test_nothing_is_lost_or_left_hanging_when_the_running_copy_goes_away(door):
    alone, out, m = [], [], [json.dumps(msg("ping", i, False)) for i in range(5)]

    def lines():
        yield m[0]
        while not out:
            time.sleep(.01)
        door.key = "changed"                    # from here on it turns us away
        yield m[1]
        end = time.time() + 5
        while not alone and time.time() < end:  # answered here without waiting for another message
            time.sleep(.01)
        assert alone == [m[1]]
        yield from m[2:]
    R.pass_on(R.Running(door.port, KEY), lines(), out.append, alone.append)
    assert len(out) == 1 and sorted(alone) == m[1:]


def test_a_room_full_of_agents(door):
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(60) as ex:
        assert {x[0] for x in ex.map(lambda i: ask(door, "POST", "/ask", Q), range(120))} == {200}


# ---------------------------------------------------------------- watches
@pytest.fixture
def w(tmp_path):
    now = [1e9]
    z = Watches(tmp_path / "w.db", lambda: now[0])
    z.now = now
    return z


class One:
    """Answers whose price of ETH is whatever we say."""
    Ask = Ask

    def __init__(self):
        self.v, self.m = 100.0, self
        self.need = lambda *g: None

    def _coin(self, c, **k):
        return c

    def price(self, c):
        if self.v == "break":
            raise RuntimeError("x")
        return self.v


def test_a_watch_goes_off_once_per_crossing(w):
    a = One()
    w.add(dict(what="price", coin="ETH"), 90, False, 7, "n", 100.0)
    fired = []
    for v in (95, 89, 80, None, "break", 85, 91, 95, 89.9, 70):
        a.v = v
        w.now[0] += 60
        fired.append(w.check(a))
    assert fired == [0, 1, 0, 0, 0, 0, 0, 0, 1, 0]            # a missing reading in between is not a crossing
    assert [x["value"] for x in w.since(0)] == [89, 89.9] and [x["value"] for x in w.since(1)] == [89.9]


def test_a_watch_already_past_its_line_waits_for_a_real_crossing(w):
    a = One()
    a.v = 50
    w.add(dict(what="price", coin="ETH"), 90, False, 1, "", 50.0)
    assert w.check(a) == 0
    a.v = 95; w.check(a); a.v = 60
    assert w.check(a) == 1
    w.now[0] += 2 * 86400
    a.v = 95; w.check(a); a.v = 60
    assert w.check(a) == 0 and w.live() == []                 # its time is up


def test_waiting_for_an_alert_wakes_up_at_once(w):
    a = One()
    w.add(dict(what="price", coin="ETH"), 90, False, 7, "", 100.0)
    a.v = 80
    threading.Timer(.15, lambda: w.check(a)).start()
    t = time.monotonic()
    assert len(w.wait(0, 5)) == 1 and time.monotonic() - t < 1.5
    t = time.monotonic()
    assert w.wait(1, .1) == [] and time.monotonic() - t < 1


def test_the_watch_tools(w):
    a = Fake()
    with pytest.raises(Ask, match="justright start"):
        a.watch("price", above=1, coin="ETH")
    a.w = w
    r = a.watch("qwap_gap", below=-.45, coin="QMS", note="buy some")
    assert r["now"] == pytest.approx(-.3, abs=.01) and "Watching qwap gap QMS below -0.45" in r["answer"]
    a.m.got["qwap"]["pools"] = pools(gap=-.48)
    assert w.check(a) == 1
    x = a.alerts()
    assert x["alerts"][0]["note"] == "buy some" and x["next_after"] == 1 and x["watches"][0]["watch"] == r["watch"] and a.alerts(after=1)["alerts"] == []
    a.unwatch(r["watch"])
    assert a.alerts()["watches"] == [] and a.alerts()["alerts"][0]["what"] == "a watch that was removed"
    for bad in (dict(what="price", coin="ETH"), dict(what="price", coin="ETH", above=1, below=2), dict(what="price", above=1), dict(what="price", coin="NOPE", above=1), dict(what="room", coin="ETH", side="long", above=1)):
        with pytest.raises(Ask):
            a.watch(**bad)
    with pytest.raises(Ask):
        a.unwatch(99)
    assert set(WHAT) == set(NEEDS)


# ---------------------------------------------------------------- the background loop
def test_only_what_was_asked_for_lately_is_kept_warm():
    now = [1000.0]
    a = Fake()
    a.m.when.update(prices=940, books=940, qwap=990, history=0)
    a.m.wanted.update(prices=900, books=900, qwap=995, history=999)
    e = R.Engine(a, clock=lambda: now[0])
    assert set(e.due()) == {"prices"}                         # one question does not keep every order book warm
    a.m.wanted_before["books"] = 860                          # asked again within 90 seconds: that is a bot
    e = R.Engine(a, clock=lambda: now[0])
    assert set(e.due()) == {"prices", "books"}                # qwap is fresh, history lasts half an hour and is not renewed early
    now[0] = 1000 + R.KEEP_HEAVY
    assert "books" not in e.due() and "prices" in e.due()
    now[0] = 1000 + R.KEEP_LIGHT
    assert e.due() == []
    e.always = True
    assert {"prices", "books", "qwap"} <= set(e.due())


def test_one_broken_part_does_not_stop_the_loop(w, capsys):
    a = Fake()
    a.m.need = lambda *g, **k: 1 / 0
    e = R.Engine(a, w)
    a.m.when["prices"], a.m.wanted["prices"] = 0, time.time()
    w.add(dict(what="price", coin="ETH"), 90, False, 7, "", 100.0)
    w.now[0] = time.time()
    e.turn()
    assert "ZeroDivisionError" in e.trouble


def test_housekeeping_does_not_count_as_somebody_asking(w):
    from justright.market import Market
    a, m = Fake(), Market(offline=True, clock=lambda: 1e9)
    e = R.Engine(a, w)
    a.m = m
    m._gas = lambda: "x"
    e.quietly(lambda: m.need("gas"))
    assert "gas" not in m.wanted and m.g("gas") == "x"
    m.need("gas")
    assert m.wanted["gas"] == 1e9 and "gas" not in m.wanted_before
    m.clock = lambda: 1e9 + 30
    m.need("gas")
    assert m.wanted_before["gas"] == 1e9


def test_memory_is_handed_back_only_when_nobody_is_there(w):
    from justright.market import Market
    now, a = [1e6], Fake()
    m = a.m = Market(offline=True, clock=lambda: now[0])
    m._gas = lambda: "x"
    e = R.Engine(a, w, clock=lambda: now[0])
    m.need("gas")
    assert not e.rest(now[0] + 60)
    now[0] += R.KEEP_LIGHT + 1
    e.busy = 1
    assert not e.rest(now[0])                                 # somebody is waiting for an answer
    e.busy = 0
    w.now[0] = now[0]
    i = w.add(dict(what="price", coin="ETH"), 1, True, 7, "", None)
    assert not e.rest(now[0])                                 # a watch needs it again in a minute
    w.drop(i)
    assert e.rest(now[0]) and m.got == {} and not e.rest(now[0])
    m.need("gas")
    assert m.g("gas") == "x"                                  # and the next question simply reads again


def test_heavy_watches_are_read_less_often(w):
    now, a, seen = [1e6], Fake(), []
    e = R.Engine(a, w, clock=lambda: now[0])
    w.check = lambda answers, heavy: seen.append(heavy)
    for _ in range(11):
        e.turn()
        now[0] += 60
    assert seen.count(False) == 11 and seen.count(True) == 3


def test_renewing_does_not_make_anyone_wait(monkeypatch):
    from justright.market import Market
    go, started = threading.Event(), threading.Event()
    m = Market(offline=True, clock=lambda: 1e9)
    m._gas = lambda: "old"
    m.need("gas")
    m._gas = lambda: (started.set(), go.wait(5), "new")[2]
    m.when["gas"] = m.when[("gas", ())] = 1e9 - 100           # 100 of its 120 seconds used
    t = threading.Thread(target=lambda: m.need("gas", early=.4))
    t.start()
    started.wait(2)
    at = time.monotonic()
    m.need("gas")
    assert m.g("gas") == "old" and time.monotonic() - at < .5
    go.set()
    t.join()
    assert m.g("gas") == "new"


# ---------------------------------------------------------------- the hourly record
def record(tmp_path, hours, now=500000 * 3600 + 60):
    p = Past(tmp_path / "h.db", lambda: now)
    with p.db:
        for h, d, f in hours:
            p.db.execute("insert into hours values(?,?,1)", (h, h * 3600))
            p.db.execute("insert into book values(?,?,?,?,?,?,?,?,?)", (h, p._id("Binance"), p._id("ETH"), 2000, 1, d, d, 5 * d, 5 * d))
            p.db.execute("insert into perp values(?,?,?,?,?,?,?)", (h, p._id("Binance"), p._id("ETH"), 2000, f, 1e6, 1e7))
    return p


def test_looking_back_is_honest_about_where_it_starts(tmp_path):
    a = Fake()
    with pytest.raises(Ask, match="justright start"):
        a.past("depth", "ETH")
    a.p = record(tmp_path, [])
    with pytest.raises(Ask, match="empty"):
        a.past("depth", "ETH")
    a.p.db.close()
    # half a day at 100, a day with a hole at 200
    (tmp_path / "b").mkdir()
    a.p = record(tmp_path / "b", [(499968 + i, 100 + i % 3, 5) for i in range(12)] + [(499992 + i, 200, 9) for i in range(9) if i != 4])
    r = a.past("depth", "ETH")
    assert r["rows"][0]["first"] == 101 and r["rows"][0]["last"] == 200 and r["rows"][0]["change_pct"] == pytest.approx(98, abs=.1)
    assert r["readings_used"] == 20 and r["hours_missing"] == 13 and "record starts" in r["answer"]
    from justright.__main__ import show
    assert "Binance" in show(r) and "is highest at 200 (" in r["answer"]
    assert a.past("funding", "ETH", place="binance", days=1)["rows"][0]["last"] == 9
    with pytest.raises(Ask, match="before anything I saw.*history"):
        a.past("depth", "ETH", day_utc="2020-01-01")
    for bad in (dict(what="depth"), dict(what="depth", coin="ETH", day_utc="yesterday"), dict(what="depth", coin="ETH", place="Nowhere")):
        with pytest.raises(Ask):
            a.past(**bad)


def test_old_hours_are_thinned_and_not_called_missing(tmp_path):
    a, now = Fake(), 500000
    a.p = record(tmp_path, [(h, 100, 5) for h in range(now - 62 * 24, now)])
    a.p.thin()
    n = a.p.db.execute("select count(*) from book where hour < ?", (now - 60 * 24,)).fetchone()[0]
    assert n == 12 and a.p.db.execute("select count(*) from book").fetchone()[0] == 12 + 60 * 24
    assert a.past("depth", "ETH", days=70)["hours_missing"] == 0


def test_an_hour_is_written_once_and_only_when_enough_was_read(tmp_path):
    class A(Fake):
        def __init__(self, got):
            super().__init__()
            m = self.m
            m.got["books"] = {("Binance", "ETH"): dict(buy=[(2001 * 1.0004, 5e4), (2010, 1e6)], sell=[(1999 * .9996, 5e4), (1990, 1e6)], mid=2000, fee=4.0, at=0)}
            m.basket = lambda: ["ETH"]
            m.coverage = lambda c: (got, 10, [])
            m.chain_ladders = lambda *a, **k: {}
    p = Past(tmp_path / "h.db", lambda: 1.8e9)
    assert p.snap(A(5)) is None and not p.has(500000)
    assert p.snap(A(9)) == .9 and p.has(500000) and p.snap(A(9)) is None
    r = p.rows("book", ["buy10", "buy50", "spread_bps"], 0, 10**6)
    assert len(r) == 1 and r[0][1] == "Binance" and 5e4 < r[0][2] < r[0][3] and r[0][4] == pytest.approx(10, abs=.1)
    assert {x[1] for x in p.rows("qwap", ["price"], 0, 10**6)} >= {"QMS/USDC", "ETH/QMS"}
