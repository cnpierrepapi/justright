"""The sums: keccak, call packing, ladders, sizes, risk, mixes, puzzle."""
import itertools, math, random
import numpy as np
import pytest
from justright import evm, ladder as L, portfolio as pf, qubo


def test_keccak_known_answers():
    assert evm.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert evm.sel("transfer(address,uint256)") == "a9059cbb"
    assert evm.keccak256(b"a" * 135) != evm.keccak256(b"a" * 136)          # block edge


def test_multicall_round_trip_and_bad_answers():
    calls = [("0x" + "11" * 20, "aabbccdd"), ("0x" + "22" * 20, "00" * 36)]
    d = evm.encode_multicall(calls)
    assert d.startswith("0x82ad56cb") and (len(d) - 10) % 64 == 0
    w = evm.word
    body = w(32) + w(2) + w(64) + w(192) + w(1) + w(64) + w(32) + w(7) + w(0) + w(64) + w(0)
    assert evm.decode_multicall("0x" + body, 2) == [w(7), None]
    with pytest.raises(ValueError):
        evm.decode_multicall("0x" + body, 3)
    with pytest.raises(ValueError):
        evm.decode_multicall("0x" + body[:-64 * 5], 2)


def test_v2_ladder_matches_the_exact_formula():
    x, y, fee = 1000.0, 2_000_000.0, 0.003
    for side in ("buy", "sell"):
        lad = L.v2_ladder(x, y, fee, side, 1.0)
        for usd in (100, 5000, 40000):
            if side == "buy":
                got = x * usd * (1 - fee) / (y + usd * (1 - fee))
                exact = usd / got
            else:                                  # sell enough to receive `usd`
                base = x * usd / (y - usd) / (1 - fee)
                exact = usd / base
            avg, filled, _ = L.walk(lad, usd)
            assert filled == pytest.approx(usd) and avg == pytest.approx(exact, rel=1e-4)


def _v3(L0, tick, ticks, fee, d0, d1, base0, side):
    return L.v3_ladder(1.0001 ** (tick / 2), L0, ticks, fee, d0, d1, base0, side, 1.0, -20000 + tick, 20000 + tick)


def test_v3_full_range_equals_v2():
    # one position across the whole range is the same thing as x*y=k
    x, y = 5000.0, 5000.0 * 1.0001 ** 1000
    liq = math.sqrt(x * y) * 1e18
    for base0, side in itertools.product((True, False), ("buy", "sell")):
        a = _v3(liq, 1000, {}, 0.003, 18, 18, base0, side)
        b = L.v2_ladder(x if base0 else y, y if base0 else x, 0.003, side, 1.0)
        for usd in (10, 100, 200):
            assert L.walk(a, usd)[0] == pytest.approx(L.walk(b, usd)[0], rel=1e-4)


def test_v3_crossing_a_range_edge_runs_out():
    # money only between ticks -100 and 100: past the edge there is nothing to trade with
    lad = _v3(1e21, 0, {-100: 1e21, 100: -1e21}, 0.0005, 18, 18, True, "buy")
    top = sum(d for _, d in lad)
    assert top == pytest.approx(1e3 * (1.0001 ** 50 - 1) / (1 - 0.0005), rel=1e-6)
    assert L.cost_bps(lad, top * 1.01, 1.0, "buy") is None


def test_v3_state_that_does_not_add_up_stops():
    lad = _v3(1e18, 0, {50: -5e18}, 0.003, 18, 18, True, "buy")
    assert max(p for p, _ in lad) < 1.0001 ** 50 / (1 - 0.003) * 1.0000001


def test_max_size_is_the_exact_edge():
    rnd = random.Random(1)
    for _ in range(200):
        side = rnd.choice(("buy", "sell"))
        p, lad = 100.0, []
        for _ in range(rnd.randint(1, 30)):
            p *= 1 + rnd.random() * 0.002 * (1 if side == "buy" else -1)
            lad.append((p, rnd.random() * 5000 + 1))
        lim = rnd.choice((5, 20, 100))
        q, more = L.max_size(lad, 100.0, side, lim)
        if q > 1:
            assert L.cost_bps(lad, q * 0.9999, 100.0, side) <= lim + 1e-6
            if not more:
                assert (L.cost_bps(lad, q * 1.001, 100.0, side) or 1e9) >= lim - 1e-6
            else:
                assert q == pytest.approx(sum(d for _, d in lad))
        else:
            assert (lad[0][0] / 100 - 1) * 1e4 * (1 if side == "buy" else -1) >= lim * 0.99


def test_cost_never_falls_as_size_grows():
    lad = L.v2_ladder(1000, 2e6, 0.003, "buy", 1.0)
    c = [L.cost_bps(lad, s, 2000.0, "buy") for s in (10, 100, 1000, 10000, 50000)]
    assert c == sorted(c) and c[0] > 30


def test_book_units_and_junk_rows():
    b = L.book([["100", "2"], ["101", "0"], ["nan", "1"], ["102", "1"]], mult=10, fee=0.001, side="buy", rate=0.999)
    assert len(b) == 2 and b[0][0] == pytest.approx(100 * 0.999 * 1.001) and b[0][1] == pytest.approx(100 * 0.999 * 20 * 1.001)
    s = L.book([["99", "1"], ["98", "1"]], side="sell")
    assert [p for p, _ in s] == [99, 98]


def test_merge_takes_cheapest_first():
    m = L.merge([("a", [(101, 10), (103, 10)]), ("b", [(102, 10)])], "buy")
    assert [n for *_, n in m] == ["a", "b", "a"] and L.split(m, 15) == {"a": 10, "b": 5}


def test_shrink_is_a_proper_risk_table():
    x = np.random.default_rng(0).normal(size=(60, 20)) * 0.03
    c = pf.shrink(x)
    assert np.allclose(c, c.T) and np.linalg.eigvalsh(c)[0] > 0


@pytest.mark.parametrize("cap", [0.1, 0.25, 1.0])
def test_mixes_add_up_and_respect_the_cap(cap):
    r = np.random.default_rng(1)
    x = r.normal(size=(120, 15)) * r.uniform(0.01, 0.08, 15) + r.normal(size=(120, 1)) * 0.02
    c = pf.shrink(x)
    w = pf.min_variance(c, cap)
    assert w.sum() == pytest.approx(1) and w.min() >= 0 and w.max() <= cap + 1e-9
    for _ in range(300):                        # nothing random beats it
        z = pf.project(r.dirichlet(np.ones(15) * 0.3), cap)
        assert w @ c @ w <= z @ c @ z + 1e-12
    for o in (pf.hrp(c), pf.inverse_vol(c), pf.min_cvar(x, cap)):
        assert o.sum() == pytest.approx(1) and o.min() >= 0


def test_min_variance_against_the_textbook_answer():
    c = np.diag([0.01, 0.04, 0.09])
    assert pf.min_variance(c, 1.0) == pytest.approx(np.array([1 / 0.01, 1 / 0.04, 1 / 0.09]) / (1 / 0.01 + 1 / 0.04 + 1 / 0.09), abs=1e-5)


@pytest.mark.parametrize("n,k", [(8, 3), (12, 4), (14, 6)])
def test_puzzle_answer_is_the_best_group_and_rule_breaking_never_pays(n, k):
    r = np.random.default_rng(n)
    a = r.normal(size=(200, n)) * r.uniform(0.01, 0.09, n)
    cov = a.T @ a / 200
    j = qubo.build([f"C{i}" for i in range(n)], cov, pick=k)
    q = {(a, b): v for a, b, v in j["terms"]}
    best = min(itertools.product((0, 1), repeat=n), key=lambda x: qubo.energy(q, x))    # every possible answer, legal or not
    assert sum(best) == k and qubo.energy(q, best) == j["energy"] and j["checked_every_combination"]
    true = min(itertools.combinations(range(n), k), key=lambda s: sum(cov[a][b] for a in s for b in s))
    assert sorted(j["answer_found_here"]) == sorted(f"C{i}" for i in true)
    raw = bytes.fromhex(j["wire_hex"])
    assert len(raw) == 6 * len(q) and all(abs(v) < 2 ** 31 for v in q.values())


def test_swap_search_finds_the_same_answer_as_trying_everything():
    r = np.random.default_rng(5)
    a = r.normal(size=(300, 16)) * r.uniform(0.01, 0.09, 16) + r.normal(size=(300, 1)) * 0.03
    q = {(i, j): v for i, j, v in qubo.build(list(range(16)), a.T @ a / 300, pick=6)["terms"]}
    assert qubo.solve(q, 16, 6)[1] == qubo.solve(q, 16, 6, limit=0)[1]
