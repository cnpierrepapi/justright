"""Group questions on a made-up market: totals, shares, trends and depth worked out by hand."""
import pytest
from justright import sources as src
from justright.answers import Answers, Ask
from justright.ladder import book
from test_answers import NOW, market

DAY = int(NOW // 86400)


def perp(v, c, vol, oi=1e6, fund=5.0, p=100.0):
    return dict(venue=v, coin=c, sym=c, mark=p, index=p, bid=p, ask=p, funding=fund, hours=8, oi=oi, vol=vol, fee=None, mult=1, rate=1)


@pytest.fixture
def a():
    m = market()
    P = [perp("Hyperliquid trade.xyz", "NVDA", 60e6, 5e6), perp("Hyperliquid trade.xyz", "SP500", 20e6), perp("Hyperliquid entropy.io", "NVDA", 5e6), perp("Lighter", "NVDA", 15e6, fund=-3.0), perp("Binance", "NVDA", 300e6, None), perp("Hyperliquid", "ETH", 900e6)]
    m.got["prices"]["all_perps"] = P
    m.got["prices"]["fair"] |= {"NVDA": dict(price=100.0, readings=5), "SP500": dict(price=100.0, readings=5)}
    m.got["kinds"] = {"NVDA": "stock", "SP500": "index", "ETH": "crypto"}
    lad = lambda depth, fee: dict(buy=book([[100.0, depth / 100], [101, 1e9]], fee=fee / 1e4, side="buy"), sell=book([[100.0, depth / 100], [99, 1e9]], fee=fee / 1e4, side="sell"), mid=100.0, fee=fee, at=NOW)
    m.got["stock_books"] = {("Hyperliquid trade.xyz", "NVDA"): lad(2e6, .9), ("Hyperliquid trade.xyz", "SP500"): lad(5e6, .9), ("Lighter", "NVDA"): lad(3e6, 0), ("Binance", "NVDA"): lad(1e6, 5)}
    m.asked_days = []

    def daily(rows, days):
        m.asked_days.append([(r["venue"], r["coin"]) for r in rows])
        up = {"Lighter": lambda i: 2e6 if i < days // 2 else 4e6}
        return {(r["venue"], r["sym"]): {DAY - days + i: up.get(r["venue"], lambda i: 10e6)(i) for i in range(days)} for r in rows}
    m.daily_volume = daily
    m.f = type("F", (), {"get": lambda s, *x, **k: type("A", (), {"data": None})()})()
    return Answers(m)


def test_which_chain_is_biggest_for_stocks(a):
    o = a.markets(kinds=["stock", "index"], where="on_chain", group_by="chain")
    t = o["rows"][0]
    assert t["chain"] == "Hyperliquid L1" and t["day_volume_usd"] == 85e6 and t["share_of_volume_pct"] == 85.0 and t["markets"] == 3
    assert "Binance" not in str(o["rows"]) and o["total_day_volume_usd"] == 100e6


def test_filters_and_ranking(a):
    assert a.markets(kinds=["stock"], group_by="venue", sort="funding", smallest_first=True)["rows"][0]["venue"] == "Lighter"
    assert a.markets(venues=["hyperliquid"], group_by="kind")["rows"][0]["kind"] == "crypto"
    assert [x["coin"] for x in a.markets(kinds=["index"], group_by="market")["rows"]] == ["SP500"]
    for bad in (dict(kinds=["memes"]), dict(where="moon"), dict(venues=["Nasdaq"]), dict(group_by="x"), dict(sort="x"), dict(coins=["NOPE"])):
        with pytest.raises(Ask):
            a.markets(**bad)


def test_two_months_back(a):
    o = a.history(kinds=["stock", "index"], where="on_chain", days=60)
    r = {x["venue"]: x for x in o["rows"]}
    assert r["Hyperliquid trade.xyz"]["average_day_usd"] == 20e6 and r["Lighter"]["average_day_usd"] == 3e6 and r["Lighter"]["second_half_against_first"] == 1.0 and r["Hyperliquid trade.xyz"]["second_half_against_first"] == 0
    assert "not past depth" in o["limits"] and o["days"] == 60


def test_history_requests_do_not_reveal_the_coin(a):
    a.history(kinds=["stock", "index"], days=60)
    a.history(kinds=["stock", "index"], days=60, coins=["SP500"])
    assert a.m.asked_days[0] == a.m.asked_days[1]


def test_depth_leaves_fees_out_and_compares_like_with_like(a):
    o = a.depth(kinds=["stock", "index"], price_move_pct=0.1)
    r = {x["venue"]: x for x in o["rows"]}
    # $2m at the middle price, then 1% dearer: 0.1% average is reached about a ninth of the way further in
    assert r["Hyperliquid trade.xyz"]["by_coin"]["NVDA"] == pytest.approx(2e6 * 1.11, rel=.01) and r["Lighter"]["by_coin"]["NVDA"] == pytest.approx(3e6 * 1.11, rel=.01)
    assert r["Lighter"]["deepest_on"] == 1 and r["Hyperliquid trade.xyz"]["deepest_on"] == 1 and o["rows"][0]["venue"] == "Hyperliquid trade.xyz"
    assert a.depth(kinds=["stock"], where="exchange")["rows"][0]["venue"] == "Binance"


def test_missing_books_are_named(a):
    a.m.got["stock_books"].pop(("Hyperliquid trade.xyz", "NVDA"))
    o = a.depth(kinds=["stock", "index"])
    assert o["answer"].startswith("INCOMPLETE") and next(x for x in o["rows"] if x["venue"] == "Hyperliquid trade.xyz")["books_missing"] == ["NVDA"]


def test_kinds_come_from_the_exchanges():
    k = src.kinds({"Binance": {"symbols": [dict(baseAsset="TSLA", underlyingType="EQUITY"), dict(baseAsset="1000PEPE", underlyingType="COIN"), dict(baseAsset="XAU", underlyingType="COMMODITY")]}, "Bybit": {"result": {"list": [dict(baseCoin="TSLA", symbolType="stock"), dict(baseCoin="EWQ", symbolType="ETF")]}},
                   "Extended": {"data": [dict(name="TSLA_24_5-USD", category="RWA", subCategory="Equity"), dict(name="BTC-USD", category="Crypto", subCategory="L1")]}, "OKX": {"data": "junk"}, "Gate": None})
    assert k["TSLA"] == "stock" and k["PEPE"] == "crypto" and k["GOLD"] == "commodity" and k["EWQ"] == "index" and k["BTC"] == "crypto" and k["SP500"] == "index"


def test_tagged_names_are_the_same_company():
    x = dict(type="PERPETUAL", status="ACTIVE", name="TSLA_24_5-USD", category="RWA", marketStats=dict(markPrice="385", fundingRate="0.00001", indexPrice="385", openInterest="1", dailyVolume="1", bidPrice="384", askPrice="386"))
    r = next(iter(src.p_extended([{"data": [x]}])))
    assert r["coin"] == "TSLA" and r["sym"] == "TSLA_24_5"
    k = next(iter(src.p_krakenf([{"tickers": [dict(tag="perpetual", symbol="PF_TSLAXUSD", pair="TSLAx:USD", markPrice=385, fundingRate=.001, openInterest=1, volumeQuote=5)]}])))
    assert k["coin"] == "TSLA" and k["sym"] == "TSLAX"


def test_blocked_venues_are_named_in_group_answers(a):
    from justright.server import run
    a.m.got["prices"]["silent"] = ["Bybit", "Paradex"]
    a.m.got["prices"]["all_perps"] = [r for r in a.m.got["prices"]["all_perps"] if r["venue"] not in ("Bybit", "Paradex")]
    assert run(a, "markets", {})["not_read"] == ["Bybit", "Paradex"]
    assert run(a, "markets", dict(where="on_chain"))["not_read"] == ["Paradex"]
    assert "Bybit" in run(a, "depth", dict(kinds=["stock"]))["warnings"][0]
    with pytest.raises(Ask, match="Bybit did not answer this machine"):
        run(a, "markets", dict(venues=["bybit"]))


def test_group_answers_print_as_a_table(a):
    from justright.__main__ import show
    out = show(a.depth(["stock"]))
    assert "all together usd" in out and "Lighter" in out.split("\n\n")[1]
