"""QWAP: the pool sums, the order book view, routes, round trips and the advice built on the study."""
import json, math
import pytest
from justright.answers import Answers, Ask
from justright.fetch import Answer
from justright.market import Market
from justright import qwap as Q

ADDR = {"WQMS": "0x" + "a1" * 20, "USDC": "0x" + "a2" * 20, "USDT": "0x" + "a3" * 20, "WETH": "0x" + "a4" * 20, "WBTC": "0x" + "a5" * 20}


def pool(a, b, x, y):
    return dict(id="0x" + (a + b).encode().hex().ljust(40, "0")[:40], t0=ADDR[a], t1=ADDR[b], s0=a, s1=b, x=x, y=y)


def pools(qms=0.5, eth=2000.0, btc=50000.0, gap=0.0):
    g = 1 + gap / 100
    return [pool("WQMS", "USDC", 6e5, 6e5 * qms * g), pool("USDT", "WQMS", 3e5 * qms / 0.5, 6e5), pool("WETH", "WQMS", 150, 150 * eth / qms), pool("WBTC", "WQMS", 5, 5 * btc / qms), pool("USDT", "USDC", 1e7, 1e7), pool("WETH", "WBTC", 400, 400 * eth / btc), pool("WETH", "USDC", .002, 3.1)]


class Fixed(Market):
    """A market with pools set by hand."""
    def __init__(self, P, eth=2000.0, btc=50000.0, swaps=(), block_time=1.8e9 - 5):
        super().__init__(offline=True, clock=lambda: 1.8e9)
        ok = lambda p: dict(price=p, readings=9, odd=0, spread_bps=1, vol=1, spot_vol=1)
        self.got = dict(prices=dict(fair={"ETH": ok(eth), "BTC": ok(btc)}, perps={}, silent=[]), qwap=dict(pools=P, count=192, block=1000, block_time=block_time, fee=.003, dec={}), qwap_flow=dict(to=1000, swaps=list(swaps), whole=True))

    def need(self, *g):
        return self


A = lambda *a, **k: Answers(Fixed(*a, **k))


def test_pool_sum_is_uniswap_v2():
    # integer formula from the router: in*997*y / (x*1000 + in*997)
    for x, y, z in ((10**21, 5 * 10**20, 10**18), (10**24, 3 * 10**11, 10**23)):
        assert Q.out(x, y, z) == pytest.approx(z * 997 * y / (x * 1000 + z * 997), rel=1e-12)


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_order_book_view_agrees_with_real_trades(side):
    x, y, w = 6e5, 3e5, 1.0
    for l in Q.levels(x, y, w, side):
        assert Q.average(x, y, w, side, l["usd"]) == pytest.approx(l["average"], rel=1e-9)
        # one more dollar after that trades at the row's price
        a = l["usd"] / l["average"]
        more = (l["usd"] + 1e-3) / Q.average(x, y, w, side, l["usd"] + 1e-3) - a
        assert 1e-3 / more == pytest.approx(l["price"], rel=1e-4)


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_just_right_size_sits_exactly_on_the_limit(side):
    x, y, fair = 6e5, 2.98e5, .5
    s = Q.room(x, y, 1.0, fair, side, .01)
    p = Q.average(x, y, 1.0, side, s)
    assert abs(p / fair - 1) == pytest.approx(.01, rel=1e-6) and s > 100
    assert Q.room(x, y * (1.2 if side == "buy" else .8), 1.0, fair, side, .01) == 0        # already past the limit: nothing fits


def test_fair_price_of_qms_is_where_the_keeper_holds_it():
    P = pools(gap=-.4)
    assert Q.anchor(P, 2000, 50000) == (.5, True)
    m, held = Q.anchor(pools(qms=.6), 2000, 50000)          # the pools moved away together: follow them, and say the rule is off
    assert m == pytest.approx(.6, rel=.01) and not held
    a = A(pools(qms=.6)).qwap()
    assert "no longer agree" in a["warnings"][0] and all("usually_off_by_in_an_hour_pct" not in x for x in a["pools"])


def test_routes_find_every_way_once_and_never_come_back():
    P = pools()
    w = Q.paths(P, "USDC", "WETH")
    assert len({str(x) for x in w}) == len(w) >= 4
    for x in w:
        assert len({i for i, _ in x}) == len(x) <= 3
        at = "USDC"
        for i, first in x:
            assert at == (P[i]["s0"] if first else P[i]["s1"])
            at = P[i]["s1"] if first else P[i]["s0"]
        assert at == "WETH"


def test_splitting_never_loses_and_helps_on_big_trades():
    P = pools()
    for put in (1, 1e3, 5e4):
        one, top, split, share, ways = Q.best_route(P, "USDC", "WQMS", put)
        assert split >= one * (1 - 1e-12) and sum(share.values()) == pytest.approx(1)
        assert one == max(Q.along([[p["x"], p["y"]] for p in P], w, put) for w in ways)
    assert split > one * 1.05 and len(share) >= 2


def test_round_trips_pay_only_when_the_gap_beats_the_fees():
    worth = dict(USDC=1, USDT=1, WETH=2000, WBTC=50000, WQMS=.5)
    assert Q.loops([p for p in pools(gap=-.5) if p["x"] > 1], worth)[3] < 0
    names, size, gain, rate = Q.loops([p for p in pools(gap=-3) if p["x"] > 1], worth)
    assert rate == pytest.approx(1 / .97 * .997 ** 3 - 1, abs=1e-4) and gain > 0 and size > 0 and names[0] == names[-1]
    a = A(pools(gap=-3)).qwap()
    assert a["round_trip"]["pays"] and "A round trip pays" in a["answer"]


def test_advice_follows_the_study():
    for g in (-.42, -.2, 0):
        a = A(pools(gap=g)).qwap()
        r = next(x for x in a["pools"] if x["pool"] == "QMS/USDC")
        assert r["off_by_pct"] == pytest.approx(g, abs=.01)
        assert (r["usually_off_by_in_an_hour_pct"], r["chance_pulled_back_within_an_hour"]) == (round(Q.later("dollar", g)[0], 2), Q.later("dollar", g)[1])
    buy, sell = A(pools(gap=-.49)).qwap_route("USDC", "QMS", 100), A(pools(gap=-.49)[:1]).qwap_route("QMS", "USDC", 100)
    around = A(pools(gap=-1.2)).qwap_route("QMS", "USDC", 100)
    assert around["route"] == "QMS > USDT > USDC"            # one pool pays too little: go round it
    assert buy["waiting_an_hour_bps"] < -8 and "Don't wait" in buy["answer"]           # cheap now, about to be pulled back up
    assert sell["waiting_an_hour_bps"] > 8 and "If it can wait" in sell["answer"]
    assert Q.later("dollar", 2) is None                      # never seen: say nothing


def swaps(net, n=300, pid=None):
    """n trades spread over the last hour that put `net` QMS into the QMS/USDC pool."""
    pid = pid or pools()[0]["id"]
    return [(641 + i * 360 // n, pid, net / n, 0, 0, net / n * .5, f"0x{i:040x}") for i in range(n)]


def test_time_to_the_next_reset_uses_the_pace_of_selling():
    # the price fell 0.2% in the last hour and is 0.3% off: another 0.2% takes about an hour
    P = pools(gap=-.3)
    x = P[0]["x"]
    r = next(z for z in A(P, swaps=swaps(x * .001)).qwap()["pools"] if z["pool"] == "QMS/USDC")
    assert r["next_reset_in_about_hours"] == pytest.approx(1.0, abs=.05)
    assert r["last_hour"]["trades"] == 300 and r["last_hour"]["wallets"] == 300 and r["last_hour"]["bought_usd"] == 0 and r["last_hour"]["sold_usd"] == pytest.approx(x * .001 * .5, rel=.01)
    # a reset halfway through: only what came after it counts
    s = swaps(x * .001)
    s.insert(150, (820, P[0]["id"], 0, 800, 1600, 0, "0x" + "9" * 40))
    r = next(z for z in A(P, swaps=s).qwap()["pools"] if z["pool"] == "QMS/USDC")
    assert r["next_reset_in_about_hours"] == pytest.approx(1.0, abs=.1)
    assert "next_reset_in_about_hours" not in next(z for z in A(P, swaps=swaps(-x * .0005)).qwap()["pools"] if z["pool"] == "QMS/USDC")      # people are buying: no slide


def test_quotes_beat_the_pool_and_keep_a_cushion():
    a = A(pools()).qwap_book("QMS")
    x, y = 6e5, 3e5
    for k in a["quotes"]:
        assert k["sell_at"] is None or k["sell_at"] < Q.average(x, y, 1, "buy", k["size_usd"])
        assert k["buy_at"] is None or k["buy_at"] > Q.average(x, y, 1, "sell", k["size_usd"])
        assert k["buy_at"] is None or k["sell_at"] is None or k["buy_at"] < a["likely_price_in_an_hour"] < k["sell_at"]
        assert (k["sell_at"] is None) == (k["room_selling_bps"] < 0)
    rich, poor = (A(pools()).qwap_book("QMS", coin_share_pct=s)["quotes"][0] for s in (100, 0))
    assert rich["room_selling_bps"] > poor["room_selling_bps"] and rich["room_buying_bps"] < poor["room_buying_bps"]


def test_the_book_reads_the_same_from_either_side():
    P = pools(gap=-.3)
    a, b = A(P).qwap_book("QMS", "ETH"), A(P).qwap_book("ETH", "QMS")
    assert a["price_now"] / .5 == pytest.approx(2000 / b["price_now"], rel=1e-5) and a["off_by_pct"] == pytest.approx(-b["off_by_pct"], abs=.01)


def test_questions_that_make_no_sense_are_sent_back():
    a = A(pools())
    for bad in (lambda: a.qwap_book("PEPE"), lambda: a.qwap_book("QMS", "QMS"), lambda: a.qwap_route("QMS", "WQMS"), lambda: a.qwap_route("QMS", "USDC", -5), lambda: a.qwap_book("ETH", "USDT")):
        with pytest.raises(Ask):
            bad()
    with pytest.raises(Ask, match="qwap_route"):
        a.qwap_book("ETH", "USDT")


def test_route_gives_a_bot_what_it_needs():
    r = A(pools()).qwap_route("USDC", "ETH", 200)
    assert r["token_path"][0] == ADDR["USDC"] and r["token_path"][-1] == ADDR["WETH"] and len(r["token_path"]) == len(r["pools"]) + 1
    assert r["accept_no_less_than"] == pytest.approx(r["get"] * .995) and r["router"].startswith("0x") and r["cost_bps"] > 0
    json.dumps(r, allow_nan=False)


def test_too_much_is_called_too_much():
    r = A(pools()).qwap_route("QMS", "USDC", 60000)
    assert r["answer"].startswith("Too much for QWAP at once") and "fits for under 1%" in r["answer"] and "bps" not in r["answer"]
    fits = r["just_right_usd"]
    assert A(pools()).qwap_route("QMS", "USDC", fits)["cost_bps"] <= 100.5 and 500 < fits < 6000
    b = A(pools()).qwap_book("QMS", usd=60000)
    assert b["quotes"] == [] and "more than this pool can price" in b["answer"]


def test_an_old_block_is_called_out():
    assert "behind" in A(pools(), block_time=1.8e9 - 900).qwap()["warnings"][0]


# ---------------------------------------------------------------- reading trades off the chain
class Rpc:
    """A small pretend QMS server that keeps count of the blocks it was asked for."""
    def __init__(self, fail=()):
        self.asked, self.fail, self.log, self.health = [], fail, [], {}

    def get(self, url, body=None, **k):
        p = body["params"][0]
        a, b = int(p["fromBlock"], 16), int(p["toBlock"], 16)
        self.asked.append((a, b))
        if any(a <= f <= b for f in self.fail):
            return Answer(None, None, "HTTP 500")
        w = lambda *v: "0x" + "".join(f"{int(x):064x}" for x in v)
        return Answer(dict(result=[dict(blockNumber=hex(n), address=POOL["id"], data=w(2e18, 0, 0, 1e6), topics=["0x0", "0x0", "0x" + "0" * 24 + "b" * 40]) for n in range(a, b + 1)]), 1.0)


POOL = pool("WQMS", "USDC", 6e5, 3e5)


def reader(net, block):
    m = Market(fetcher=net, clock=lambda: 1.8e9)
    m.got = dict(qwap=dict(pools=[POOL], block=block, dec={POOL["id"]: (18, 6)}))
    return m


def test_only_new_blocks_are_asked_for():
    net = Rpc()
    m = reader(net, 5000)
    m.got["qwap_flow"] = m._qwap_flow()
    assert len(m.got["qwap_flow"]["swaps"]) == 360 and m.swaps[0][:6] == (4641, POOL["id"], 2.0, 0, 0, 1.0)
    net.asked.clear()
    m.got["qwap"]["block"] = 5007
    f = m._qwap_flow()
    assert net.asked == [(5001, 5007)] and len(f["swaps"]) == 360 and f["swaps"][0][0] == 4648 and f["swaps"][-1][0] == 5007


def test_a_hole_in_the_last_hour_is_reported_and_read_again():
    net = Rpc(fail=(4900,))
    m = reader(net, 5000)
    m.got["qwap_flow"] = f = m._qwap_flow()
    assert not f["whole"] and "did not come" in m.problems["qwap_flow"][0]
    net.fail = ()
    f = m._qwap_flow()
    assert f["whole"] and len(f["swaps"]) == 360 and len({s[0] for s in f["swaps"]}) == 360
