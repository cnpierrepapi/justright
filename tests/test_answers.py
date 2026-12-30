"""Answers on a small made-up market where the right result can be worked out by hand."""
import json, math, random, time
import pytest
from justright import sources as src
from justright.answers import Answers, Ask
from justright.ladder import book
from justright.market import Market
from justright.models import Risk, funding_guess, wipeout_distance
from justright.record import Diary

NOW = 1_800_000_000.0


class Fake(Market):
    def __init__(self):
        super().__init__(cache_dir=None, offline=True, fetcher=object(), clock=lambda: NOW)
        self.asked_for = []

    def need(self, *g):
        self.asked_for.append(g)
        return self


def candles(seed, daily, days=125, p=100.0):
    r, out, h0 = random.Random(seed), [], int(NOW // 86400 - days) * 24
    for i in range(days * 24):
        q = p * math.exp(r.gauss(0, daily / 24 ** .5))
        out.append((h0 + i, max(p, q) * 1.0005, min(p, q) * 0.9995, q, 1e6))
        p = q
    return out


def market():
    m = Fake()
    fair = {"BTC": 50000.0, "ETH": 2000.0, "SOL": 100.0}
    perps, spots, books = {}, {}, {}
    for c, p in fair.items():
        for v, fund, fee in (("Binance", 10.0, 5.0), ("Hyperliquid", -20.0, 4.5), ("Lighter", 10.0, 0.0)):
            perps[(v, c)] = dict(venue=v, coin=c, mark=p, index=p, bid=p, ask=p, funding=fund, hours=8, oi=1e9, vol=1e9 if v != "Lighter" else 50_000, fee=None, sym=c, mult=1, rate=1)
            books[(v, c)] = dict(buy=book([[p, 1e6 / p], [p * 1.01, 1e9 / p]], fee=fee / 1e4, side="buy"), sell=book([[p, 1e6 / p], [p * .99, 1e9 / p]], fee=fee / 1e4, side="sell"), mid=p, fee=fee, at=NOW)
        spots[("Binance spot", c)] = dict(vol=1e9, quote="USDT")
        books[("Binance spot", c)] = dict(buy=book([[p, 1e6 / p], [p * 1.01, 1e9 / p]], fee=.001, side="buy"), sell=book([[p, 1e6 / p], [p * .99, 1e9 / p]], fee=.001, side="sell"), mid=p, fee=10, at=NOW)
    m.got = dict(prices=dict(fair={c: dict(price=p, readings=9, odd=0, spread_bps=3, vol=3e9, spot_vol=1e9) for c, p in fair.items()}, perps=perps, spots=spots, rate={"USDT": 1, "USDC": 1}, rows=12), books=books, pools=dict(state={}, facts={}), gas={}, bridges={}, funding_history={}, lending=[], safety=dict(chains={}, hacks=[]), context={}, wallets={},
                 history={"BTC": candles(1, .02, p=50000), "ETH": candles(2, .03, p=2000), "SOL": candles(3, .05)})
    m.asked = {c: {"Binance", "Hyperliquid", "Lighter", "Binance spot"} for c in fair}
    m.reg = dict(m.reg, pools=[], chains={})
    return m


@pytest.fixture
def a():
    return Answers(market(), Diary(":memory:"))


def test_where_long_adds_up(a):
    o = a.where("ETH", "long", 10000, 7)
    b = o["best"]
    assert b["place"] == "Hyperliquid"                              # longs are paid there
    g = funding_guess(-20, -5, 7)[0]                                # the middle of 10 and -20; Lighter is too quiet to count
    assert b["cost_bps"] == pytest.approx(4.5 * 2 + g / 100 * 7 / 365 * 1e4, abs=0.1)
    assert b["cost_usd"] == pytest.approx(b["cost_bps"], abs=0.1)    # $10,000: a bp is a dollar
    assert o["complete"] and o["places_read"] == "4 of 4"


def test_where_short_flips_the_holding_cost(a):
    o = a.where("ETH", "short", 1000, 7)
    assert o["best"]["place"] == "Lighter" and o["best"]["hold_bps"] < 0
    assert all(x["kind"] == "futures" for x in [o["best"], *o["others"]])


def test_a_place_with_two_rates_uses_the_right_one(a):
    x = dict(a.m.got["prices"]["perps"][("Binance", "ETH")], venue="GMX", funding=60.0, short_pays=-40.0)
    a.m.got["prices"]["perps"][("GMX", "ETH")] = x
    a.m.got["books"][("GMX", "ETH")] = a.m.got["books"][("Binance", "ETH")]
    usual = a._median_funding("ETH")
    row = lambda side: next(z for z in a._futures("ETH", side, 1000, 7) if z["place"] == "GMX")
    assert row("long")["hold"] == pytest.approx(funding_guess(60, 60, 7)[0] / 100 * 7 / 365 * 1e4) and row("long")["funding_now"] == 60
    assert row("short")["hold"] == pytest.approx(funding_guess(40, 40, 7)[0] / 100 * 7 / 365 * -1e4) and row("short")["funding_now"] == 40
    del a.m.got["prices"]["perps"][("GMX", "ETH")]
    assert a._median_funding("ETH") == usual                         # borrowing fees don't distort what is normal elsewhere


def test_quiet_market_is_not_recommended_for_a_big_size(a):
    o = a.where("ETH", "short", 20000, 7)                            # Lighter trades only $50k a day here
    assert o["best"]["place"] != "Lighter"
    assert next(x for x in o["others"] if x["place"] == "Lighter")["quiet_market"]


def test_a_size_nobody_can_take_is_called_too_much(a):
    assert "Too much" not in a.where("ETH", "long", 5e6, 7)["answer"]       # 1% deeper there is $1bn: dear, but it fits
    for b in a.m.got["books"].values():
        for s in ("buy", "sell"):
            b[s] = [b[s][0], (b[s][0][0] * (1.2 if s == "buy" else .8), 1e9)]
    o = a.where("ETH", "long", 5e7, 7)
    assert o["answer"].startswith("Too much for any one place") and "Ask 'size'" in o["answer"]


def test_worst_is_the_dearest_place_whose_book_was_read(a):
    a.m.got["prices"]["perps"][("Orderly", "ETH")] = dict(a.m.got["prices"]["perps"][("Binance", "ETH")], venue="Orderly", funding=500.0)
    o = a.where("ETH", "long", 10000, 7)
    assert o["worst"]["place"] != "Orderly"                          # no book was read for it, so nothing is claimed about it
    assert o["worst"]["cost_usd"] >= max(x["cost_usd"] for x in [o["best"], *o["others"]] if x["place"] != "Orderly") - .01


def test_missing_places_are_shouted_about(a):
    for v in ("Hyperliquid", "Lighter"):
        a.m.got["books"].pop((v, "ETH"))
    o = a.where("ETH", "long", 1000, 7)
    assert o["answer"].startswith("INCOMPLETE") and not o["complete"] and "Hyperliquid" in o["places_missing"]
    assert a.d.board()["calls_saved"] == 0                           # and it never goes in the diary


def test_size_is_the_edge_of_the_limit(a):
    o = a.size("ETH", "long", max_cost_pct=0.1)
    x = {p["place"]: p for p in o["places"]}
    # Hyperliquid: 4.5 bps fee, $1m at the price, then 1% dearer. Volume cap 1% of $1b, open positions cap 2% of $1b.
    q = x["Hyperliquid"]["just_right_usd"]
    d = (q - 1000450) / 1000450
    assert 1_000_450 < q < 1_100_000 and d < 0.08
    assert x["Lighter"]["just_right_usd"] == 500 and "volume" in x["Lighter"]["limited_by"]


def test_account_size_keeps_the_loss_to_the_limit(a):
    o = a.size("SOL", "long", account_usd=10000, risk_pct=2, days=7)
    R = Risk(a.m.g("history"), NOW)
    assert o["your_account"]["position_usd"] * R.dip("SOL", "long", 7) == pytest.approx(200, rel=0.01)


def test_no_arbitrage_when_there_is_none_and_yes_when_there_is(a):
    for k in list(a.m.got["prices"]["perps"]):
        a.m.got["prices"]["perps"][k]["funding"] = 5.0
    o = a.arbitrage("ETH", 5000, 7)
    assert o["answer"].startswith("No.") and not o["price_gaps"]     # one spot place only
    p = 2000 * 1.01
    a.m.got["books"][("Gate spot", "ETH")] = dict(buy=book([[p, 1e3]], fee=.002, side="buy"), sell=book([[p, 1e3]], fee=.002, side="sell"), mid=p, fee=20, at=NOW)
    a.m.got["prices"]["spots"][("Gate spot", "ETH")] = dict(vol=1e8, quote="USDT")
    o = a.arbitrage("ETH", 5000, 7)
    g = o["price_gaps"][0]
    assert (g["buy"], g["sell"]) == ("Binance spot", "Gate spot") and g["after_bridge_usd"] == pytest.approx(5000 * (.01 - .001 - .00202), rel=.05)
    a.m.got["wallets"] = {"Gate spot": {"ETH": (False, True, None)}}
    o = a.arbitrage("ETH", 5000, 7)
    assert o["price_gaps"][0]["blocked"] == "Gate spot has closed ETH deposits" and o["answer"].startswith("No.")


def test_holding_cost_gaps_are_cut_to_what_past_calls_earned(a):
    a.m.got["prices"]["perps"][("Hyperliquid", "ETH")]["funding"] = -200.0
    o = a.arbitrage("ETH", 5000, 7)
    g = o["holding_cost_gaps"][0]
    assert g["long_on"] == "Hyperliquid" and 0.4 < g["realistic_usd"] / g["forecast_usd"] < 0.6 and "bet" in o["answer"]


def test_risk_makes_sense(a):
    o = a.risk("SOL", "long", 7, 10)
    t = list(o["chance_of_wipeout_by_leverage"].values())
    assert t == sorted(t) and 0 <= t[0] <= t[-1] <= 1
    assert o["normal_move"] == pytest.approx(.05 * 7 ** .5, rel=.35)
    assert a.risk("BTC", "long", 7)["normal_move"] < o["normal_move"]
    d = list(o["chance_and_size_of_move_against_you"].values())
    assert d == sorted(d)


def test_risk_grows_with_time_and_never_leaves_0_to_1(a):
    R = Risk(a.m.g("history"), NOW)
    for side in ("long", "short"):
        v = [R.touch("SOL", side, .15, d) for d in (.05, .5, 1, 2, 3, 5, 7, 10, 14, 21, 30, 90, 365)]
        assert all(0 <= x <= 1 for x in v) and all(b >= x - .02 for x, b in zip(v, v[1:]))
        assert R.touch("SOL", side, R.dip("SOL", side, 7), 7) == pytest.approx(.05, abs=.003)
    assert R.touch("SOL", "long", .99, 1) < .001 and R.swing("NOPE", 7) is None


def test_mix_prefers_the_calm_coin_and_adds_to_100(a):
    o = a.mix(["BTC", "ETH", "SOL"], max_each_pct=60, usd=1000)
    w = o["weights_pct"]
    assert sum(w.values()) == pytest.approx(100, abs=.3) and list(w)[0] == "BTC" and w["BTC"] <= 60.01
    q = a.mix(["BTC", "ETH", "SOL"], qubo=True, pick=2)["qms_job"]
    assert q["answer_found_here"] == ["BTC", "ETH"] and "terms" not in q
    with pytest.raises(Ask):
        a.mix(["BTC"])


@pytest.mark.parametrize("bad", [dict(asset="ETH", side="up"), dict(asset="ETH", usd=-5), dict(asset="ETH", usd="lots"), dict(asset="ETH", leverage=0), dict(asset="NOPE"), dict(asset=""), dict(asset="ETH", funds_on="Mars"), dict(asset="ETH", days=1e9), dict(asset="ETH'; drop table said;--"), dict(asset="ETH", only="all"), dict(asset="ETH", usd=1e8)])
def test_bad_questions_get_a_helpful_no(a, bad):
    with pytest.raises(Ask) as e:
        a.where(**bad)
    assert 10 < len(str(e.value)) < 300


def test_same_groups_whatever_the_coin_side_or_size(a):
    seen = []
    for kw in (dict(asset="ETH", side="long", usd=5000), dict(asset="SOL", side="short", usd=77), dict(asset="BTC", side="buy", usd=1e6)):
        a.m.asked_for.clear()
        a.where(**kw)
        seen.append({g for x in a.m.asked_for for g in x})
    assert seen[0] == seen[1] == seen[2] and not a.m.extra


def test_live_is_the_only_way_to_name_a_coin(a):
    a.m.got["prices"]["fair"]["WIF"] = dict(a.m.got["prices"]["fair"]["SOL"])
    base = a.m.basket()
    with pytest.raises(Ask):
        a.size("WIF")
    assert a.m.basket() == base
    with pytest.raises(Ask):
        a.size("WIF", live=True)
    assert a.m.basket() == base + ["WIF"]


# ---------------------------------------------------------------- the diary
def test_diary_scores_a_finished_call_with_real_funding():
    d = Diary(":memory:")
    day = int(NOW // 86400)
    d.say("where", "ETH", "long", 1000, 7, "Hyperliquid", "Binance", dict(pick_trade_bps=9, other_trade_bps=10), at=NOW)
    assert d.settle(NOW + 86400) == 0 and d.board()["waiting"] == 1
    d.save_funding([(v, "ETH", day + i, r) for i in range(9) for v, r in (("Hyperliquid", 0.0), ("Binance", 36.5))])
    assert d.settle(NOW + 9 * 86400) == 1
    assert d.board()["where"]["average_saving_bps"] == pytest.approx(1 + 36.5 / 100 * 7 / 365 * 1e4)


def test_diary_does_not_guess_when_data_is_missing():
    d = Diary(":memory:")
    d.say("where", "ETH", "long", 1000, 7, "A", "B", dict(pick_trade_bps=9, other_trade_bps=10), at=NOW)
    assert d.settle(NOW + 10 * 86400) == 0
    d.settle(NOW + 40 * 86400)
    assert d.board()["could_not_score"] == 1 and "where" not in d.board()


def test_automatic_calls_are_saved_once_a_day():
    d = Diary(":memory:")
    for _ in range(3):
        d.say("where", "ETH", "long", 1, 7, "A", "B", {}, 1, NOW)
    d.say("where", "ETH", "long", 1, 7, "A", "B", {}, 1, NOW + 86400)
    assert d.board()["calls_saved"] == 2


def test_dips_are_scored(a):
    d = a.d
    d.say("dip", "SOL", "long", 0, 7, "", "", dict(drop=.1, chance=.05), at=NOW)
    d.settle(NOW + 8 * 86400, lambda *x: .2)
    assert d.board()["dips"] == dict(scored=1, we_said=.05, happened=1.0)


def test_gap_age_survives_and_resets():
    d = Diary(":memory:")
    assert d.gap("ETH|A|B", 1000.0) == 1000.0 and d.gap("ETH|A|B", 1000.0 + 3600) == 1000.0 and d.gap("ETH|A|B", 1e6) == 1e6


def test_rates_put_main_pools_first_and_ignore_impossible_ones(a):
    a.m.got["prices"]["fair"]["USDC"] = dict(price=1.0, readings=9)
    x = dict(coin="USDC", rewards=0, usual=4.0, in_use=.8, size_usd=1e7)
    a.m.got["lending"] = [dict(x, chain="Base", where="aave-v3", supply=3.6, borrow=4.7, main=True), dict(x, chain="Solana", where="kamino-lend", supply=8.0, borrow=None, main=False), dict(x, chain="Ethereum", where="fluid-lending", supply=5.2, borrow=.9, main=True)]
    o = a.rates("USDC")
    assert "5.20%" in o["answer"] and "4.70% on aave-v3" in o["answer"] and "0.90" not in o["answer"] and "side market" in o["answer"]


def test_a_blocked_exchange_is_named_and_never_just_vanishes(a):
    """Seen on a machine in the US: Binance and Bybit refused, and the answer listed the rest as if that were everyone."""
    from justright.server import run
    a.m.got["prices"]["silent"] = ["Bybit", "OKX spot"]
    o = run(a, "size", dict(asset="ETH", side="long"))
    assert o["not_read"] == ["Bybit", "OKX spot"] and "could not read Bybit, OKX spot" in " ".join(o["warnings"]) and "Bybit" in o["places_missing"]
    assert run(a, "where", dict(asset="ETH", side="long", usd=5000, only="futures"))["not_read"] == ["Bybit"]
    assert run(a, "where", dict(asset="ETH", side="buy", usd=5000))["not_read"] == ["OKX spot"]        # futures can't be bought outright
    assert "not_read" not in run(a, "where", dict(asset="ETH", side="long", usd=5000, only="own_keys"))
    assert "not_read" not in run(a, "risk", dict(asset="ETH"))


def test_many_silent_exchanges_make_it_incomplete(a):
    a.m.got["prices"]["silent"] = ["Bybit", "OKX", "Gate"]
    o = a.where("ETH", "long", 5000, 7)
    assert not o["complete"] and o["answer"].startswith("INCOMPLETE")


def test_a_small_mix_is_a_real_choice_and_says_so_when_it_is_not(a):
    o = a.mix(["BTC", "ETH", "SOL"])
    assert o["most_in_one_coin_pct"] == pytest.approx(66.7, abs=.1) and 50 < o["weights_pct"]["BTC"] < 62.4 and "warnings" not in o          # 62.4 by hand, before shrinking
    assert "An equal split: wilder" in o["answer"]
    o = a.mix(["BTC", "ETH", "SOL"], max_each_pct=25)
    assert set(o["weights_pct"].values()) == {33.3} and "only an equal split" in o["warnings"][0] and "An equal split: about the same" in o["answer"]
