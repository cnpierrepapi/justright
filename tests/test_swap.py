"""Swaps on a made-up chain where every number can be worked out by hand."""
import pytest
from justright.answers import Answers, Ask
from justright.pools import SIZES, ladder, quote_call
from test_answers import NOW, Fake, market

U, T, E, D = ("0x" + c * 40 for c in "1234")


def setup():
    m = market()
    tok = {U: ["USDC", "USDC", 6, 2], T: ["USDT", "USDT", 6, 2], E: ["ETH", "WETH", 18, 2], D: ["DAI", "DAI", 18, 2]}
    m.reg = dict(m.reg, chains={n: dict(id=i, native="ETH", rpc=[], opstack=False) for i, n in enumerate(("Big", "Small"))}, tokens={"Big": tok, "Small": tok}, pools=[
        dict(chain="Big", id="0xa", dex="curve", kind="curve", t0=U, t1=T, i=0, j=1, style="int128"),
        dict(chain="Small", id="0xb", dex="uniswap", kind="v2", t0=U, t1=T, fee=1),
        dict(chain="Big", id="0xc", dex="uniswap", kind="v2", t0=U, t1=E, fee=30)])
    flat = [(float(s), s * 0.9999) for s in SIZES if s <= 1e6]                         # a flat 0.01% up to $1m, then nothing
    m.got["pools"] = dict(facts={"Big": dict(read_at=NOW, block_time=NOW), "Small": dict(read_at=NOW, block_time=NOW)}, state={
        ("0xa", U, T): {"kind": "quoted", "0": flat, "1": flat}, "0xb": dict(kind="v2", r0=2e5 * 1e6, r1=2e5 * 1e6, fee=.0001), "0xc": dict(kind="v2", r0=2e7 * 1e6, r1=1e4 * 1e18, fee=.003)})
    m.got["prices"]["fair"] |= {c: dict(price=1.0, readings=9, odd=0, spread_bps=1, vol=1e9, spot_vol=1e9) for c in ("USDC", "USDT", "DAI")}
    m.got["gas"] = {"Big": dict(swap_usd=.05), "Small": dict(swap_usd=0.0)}
    m.when["pools"] = NOW
    return Answers(m)


def test_deepest_and_cheapest():
    a = setup()
    o = a.swap("USDC", "USDT", rank="deepest")
    p = {x["place"]: x for x in o["places"]}
    assert o["answer"].startswith("Big has the most room") and list(p)[0] == "Big"
    assert p["Big"]["room_usd"] == pytest.approx(1e6, rel=.002) and p["Big"]["cost_pct"] == pytest.approx(.01, abs=1e-4)
    # x*y=k with 200,000 a side: even $100 costs 0.06% there, so there is no room at 0.05%
    assert p["Small"]["room_usd"] == 0
    assert "ETH" not in o["answer"]


def test_named_chain_and_does_it_fit():
    a = setup()
    assert a.swap("USDC", "USDT", usd=5e5, rank="deepest", chains=["Big"])["answer"].startswith("Yes, $500,000 fits. On Big")
    o = a.swap("USDC", "USDT", usd=5e5, rank="deepest", chains=["Small"])
    assert o["answer"].startswith("No, $500,000 is too much") and "most room is on Big" in o["answer"]
    with pytest.raises(Ask, match="chain must be one of"):
        a.swap("USDC", "USDT", chains=["Mars"])


def test_ties_go_to_the_place_with_more_room():
    a = setup()
    a.m.got["pools"]["state"]["0xb"] = dict(kind="v2", r0=3e10 * 1e6, r1=3e10 * 1e6, fee=.0001)
    a.m.memo.clear()
    o = a.swap("USDC", "USDT", usd=1000)
    assert o["places"][0]["place"] == "Small"                        # 0.01% each, but no gas and more room


def test_coin_to_coin_goes_through_dollars():
    a = setup()
    o = a.swap("ETH", "BTC", usd=1000, only="exchange")
    assert o["places"][0]["cost_pct"] == pytest.approx(.2, abs=.01)  # two 0.1% trades on Binance spot


def test_swap_refuses_nonsense():
    a = setup()
    for k in (dict(sell="USDC", buy="USDC"), dict(sell="USDC", buy="NOPE"), dict(sell="USDC", buy="USDT", rank="best"), dict(sell="USDC", buy="USDT", usd=-1), dict(sell="USDC", buy="DAI", only="chain")):
        with pytest.raises(Ask):
            a.swap(**k)
    with pytest.raises(Ask, match="swap"):
        a.where("USDC", "long", 1000)


def test_quoted_pool_ladder_both_ways():
    p = dict(id="0xa", kind="curve", t0=U, t1=T, i=0, j=1, style="int128")
    tok = {U: ["USDC", "USDC", 6, 2], T: ["USDT", "USDT", 6, 2]}
    s = {"kind": "quoted", "0": [(100, 99.9), (1000, 998)], "1": [(100, 99.8), (1000, 997)]}
    buy, other, mid = ladder(p, s, tok, "USDT", "buy", {"USDC": 1.0})
    assert other == "USDC" and [round(d) for _, d in buy] == [100, 900] and buy[1][0] == pytest.approx(900 / 898.1)
    sell, _, _ = ladder(p, s, tok, "USDT", "sell", {"USDC": 1.0})
    assert sell[0] == (pytest.approx(.998), pytest.approx(99.8)) and mid == pytest.approx((100 / 99.9 + .998) / 2)
    assert ladder(p, {"kind": "quoted", "0": [], "1": [(1, 1)]}, tok, "USDT", "buy", {"USDC": 1.0})[0] == []


def test_quote_calls_are_packed_right():
    to, data = quote_call(dict(id="0xpool", kind="curve", i=1, j=2, style="int128"), False, 5)
    assert to == "0xpool" and data.startswith("5e0d443f") and data.endswith("5".rjust(64, "0")) and int(data[8:72], 16) == 2
    k = dict(kind="v4hook", quoter="0xq", t0=U, t1=T, fee=500, ts=10, hook="0x" + "9" * 40)
    assert (len(quote_call(k, True, 7)[1]) - 8) == 64 * 10
