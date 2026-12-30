"""Turns 'pick the calmest group of coins' into the yes/no puzzle QMS miners solve (a QUBO), solves a copy here, and checks it.

Format follows the public QuboDesk client on QMS testnet: up to 256 yes/no variables, whole-number weights,
upper triangle, energy = sum of Q[i][j] over chosen pairs i <= j. Lower is better.
"""
import hashlib, itertools, struct


def energy(q, x):
    on = [i for i, b in enumerate(x) if b]
    return sum(q.get((i, j), 0) for a, i in enumerate(on) for j in on[a:])


def build(coins, cov, cap=0.25, pick=None, scale=1_000_000):
    """Choose exactly k coins, held equally, with the least risk. The penalty is big enough that breaking the rule never pays."""
    n = len(coins)
    k = int(pick) if pick else max(2, min(n, round(1 / cap) if cap < 1 else 4))
    if not 1 <= k <= n:
        raise ValueError(f"pick must be between 1 and {n}")
    c = [[float(cov[i][j]) / k ** 2 for j in range(n)] for i in range(n)]
    big = sum(abs(c[i][j]) for i in range(n) for j in range(n)) or 1.0
    m = scale / big
    # choosing one coin too many or too few must cost more than any risk it could save
    pen = 1 + max(sum(abs(c[i][j]) * m * (1 if i == j else 2) for j in range(n)) for i in range(n))
    pen = int(pen) + 2 * n * n                  # room for rounding every entry to a whole number
    q = {}
    for i in range(n):
        q[(i, i)] = round(c[i][i] * m) + pen * (1 - 2 * k)
        for j in range(i + 1, n):
            q[(i, j)] = round(2 * c[i][j] * m) + 2 * pen
    if max(abs(v) for v in q.values()) >= 2 ** 31:
        raise ValueError("weights too large for the 32-bit format")
    x, e, exact = solve(q, n, k)
    wire = b"".join(struct.pack(">BBi", i, j, v) for (i, j), v in sorted(q.items()) if v)
    return dict(question=f"pick the {k} coins whose equal mix swings least", variables=n, pick=k, coins=list(coins), terms=[[i, j, v] for (i, j), v in sorted(q.items()) if v], offset=pen * k * k, wire_hex=wire.hex(), wire_sha256=hashlib.sha256(wire).hexdigest(),
                answer_found_here=[coins[i] for i in range(n) if x[i]], energy=e, checked_every_combination=exact, note="Not posted anywhere. A job posted to QMS is public. The paid marketplace is planned for QMS v2 and is not live, so this follows QuboDesk's published format and may need changes.")


def solve(q, n, k, limit=300_000):
    """Every combination when that is small enough, otherwise swap search from many starts."""
    import math, random
    if math.comb(n, k) <= limit:
        d = [q[(i, i)] for i in range(n)]
        o = [[q.get((min(i, j), max(i, j)), 0) if i != j else 0 for j in range(n)] for i in range(n)]
        best = min(itertools.combinations(range(n), k), key=lambda s: sum(d[i] for i in s) + sum(o[a][b] for a, b in itertools.combinations(s, 2)))
        x = [int(i in best) for i in range(n)]
        return x, energy(q, x), True
    rnd, best = random.Random(7), None
    w = lambda i, j: q.get((min(i, j), max(i, j)), 0)
    for _ in range(60):
        s = set(rnd.sample(range(n), k))
        f = [sum(w(i, j) for j in s if j != i) for i in range(n)]
        while True:
            m = min(((q[(b, b)] + f[b] - w(a, b) - q[(a, a)] - f[a], a, b) for a in s for b in range(n) if b not in s), default=(0, 0, 0))
            if m[0] >= 0:
                break
            _, a, b = m
            s.remove(a), s.add(b)
            for i in range(n):
                f[i] += (w(i, b) if i != b else 0) - (w(i, a) if i != a else 0)
        x = [int(i in s) for i in range(n)]
        e = energy(q, x)
        if best is None or e < best[1]:
            best = (x, e)
    return best[0], best[1], False
