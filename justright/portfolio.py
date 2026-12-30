"""Mixes built from risk only. No return forecasts, because past returns did not predict next month's in our tests."""
import numpy as np


def shrink(r):
    """Ledoit & Wolf (2004): pull the noisy covariance toward a constant-correlation target by the amount the data justifies."""
    x = np.asarray(r, float) - np.mean(r, 0)
    t, n = x.shape
    s = x.T @ x / t
    if n == 1:
        return s
    sd = np.sqrt(np.maximum(np.diag(s), 1e-12))
    c = s / np.outer(sd, sd)
    rbar = (c.sum() - n) / (n * (n - 1))
    f = rbar * np.outer(sd, sd)
    np.fill_diagonal(f, sd ** 2)
    y = x ** 2
    pi = (y.T @ y / t - s ** 2)
    th = ((x ** 3).T @ x) / t - np.diag(s)[:, None] * s
    np.fill_diagonal(th, 0)
    rho = np.trace(pi) + rbar * ((sd[None, :] / sd[:, None]) * th).sum()
    g = ((f - s) ** 2).sum()
    k = max(0.0, min(1.0, (pi.sum() - rho) / g / t)) if g > 0 else 1.0
    return k * f + (1 - k) * s


def project(v, cap):
    """Closest weights that sum to 1 with each between 0 and cap."""
    if cap * len(v) <= 1:
        return np.full(len(v), 1 / len(v))
    lo, hi = v.min() - 1, v.max()
    for _ in range(60):
        m = (lo + hi) / 2
        if np.clip(v - m, 0, cap).sum() > 1:
            lo = m
        else:
            hi = m
    w = np.clip(v - hi, 0, cap)
    return w / w.sum()


def min_variance(c, cap=0.25, steps=600):
    c = np.asarray(c, float)
    n = len(c)
    lr = 1 / np.linalg.eigvalsh(c)[-1]
    w = z = project(np.full(n, 1 / n), cap)
    a = 1.0
    for _ in range(steps):
        nw = project(z - lr * (c @ z), cap)
        b = (1 + (1 + 4 * a * a) ** 0.5) / 2
        z = nw + (a - 1) / b * (nw - w)
        if np.abs(nw - w).max() < 1e-9:
            w = nw
            break
        w, a = nw, b
    return w


def inverse_vol(c):
    w = 1 / np.sqrt(np.diag(c))
    return w / w.sum()


def hrp(c):
    """Lopez de Prado (2016): group coins that move together, then split risk down the tree."""
    c = np.asarray(c, float)
    n = len(c)
    if n == 1:
        return np.ones(1)
    sd = np.sqrt(np.diag(c))
    d = np.sqrt(np.clip((1 - c / np.outer(sd, sd)) / 2, 0, 1))
    e = np.sqrt(((d[:, None, :] - d[None, :, :]) ** 2).sum(2))
    groups = [[i] for i in range(n)]
    m = e.copy()
    np.fill_diagonal(m, np.inf)
    alive = list(range(n))
    while len(alive) > 1:
        sub = m[np.ix_(alive, alive)]
        i, j = np.unravel_index(np.argmin(sub), sub.shape)
        a, b = alive[min(i, j)], alive[max(i, j)]
        groups[a] = groups[a] + groups[b]
        m[a, :] = np.minimum(m[a, :], m[b, :])
        m[:, a] = m[a, :]
        m[a, a] = np.inf
        alive.remove(b)
    order, w = groups[alive[0]], np.ones(n)

    def var(ix):
        s = c[np.ix_(ix, ix)]
        v = 1 / np.diag(s)
        v /= v.sum()
        return v @ s @ v
    stack = [order]
    while stack:
        g = stack.pop()
        if len(g) < 2:
            continue
        l, r = g[:len(g) // 2], g[len(g) // 2:]
        a = 1 - var(l) / (var(l) + var(r))
        w[l] *= a
        w[r] *= 1 - a
        stack += [l, r]
    return w / w.sum()


def min_cvar(r, cap=0.25, tail=0.05, steps=400):
    """Rockafellar & Uryasev (2000): smallest average loss on the worst days. Solved by averaged subgradient steps."""
    r = np.asarray(r, float)
    n = r.shape[1]
    w = project(np.full(n, 1 / n), cap)
    best, val, k = w, np.inf, max(1, int(len(r) * tail))
    scale = np.abs(r).mean() + 1e-12
    for i in range(steps):
        p = r @ w
        bad = np.argpartition(p, k - 1)[:k]
        v = -p[bad].mean()
        if v < val:
            best, val = w, v
        w = project(w + 0.15 / scale / (i + 10) * r[bad].mean(0), cap)
    return best
