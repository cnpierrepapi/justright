"""Which risk forecast is best, and are the 'chance of being wiped out' numbers honest? Fitted on year 1, scored on year 2."""
import json, numpy as np, pathlib
B = pathlib.Path(__file__).parents[1]
H = json.load(open(B / "research/hist/hourly.json")); H = {c: np.array(v, float) for c, v in H.items() if len(v) > 17000}
RV, MAE = {}, {}
for c, a in H.items():
    n = len(a) // 24 * 24; a = a[-n:]
    r = np.diff(np.log(a[:, 3]), prepend=np.log(a[0, 3])); RV[c] = (r ** 2).reshape(-1, 24).sum(1)
D = min(len(v) for v in RV.values()); print("coins", len(RV), "days", D)
def feats(v):
    c = np.cumsum(np.insert(v, 0, 0)); m = lambda k: np.array([np.nan] * (k - 1) + list((c[k:] - c[:-k]) / k))
    e = np.empty_like(v); e[0] = v[:20].mean()
    for i in range(1, len(v)): e[i] = .94 * e[i - 1] + .06 * v[i]
    return dict(d1=m(1), d7=m(7), d30=m(30), d90=m(90), ewma=e)
F = {c: feats(v[-D:]) for c, v in RV.items()}; cs = list(F); eps = 1e-8
mk = np.mean([RV[c][-D:] for c in cs], 0); FM = feats(mk); cut = D // 2
q = lambda y, f: np.mean(y / f - np.log(y / f) - 1)
out = {}
for h in (1, 3, 7, 14, 30):
    Y = {c: np.array([RV[c][-D:][i + 1:i + 1 + h].mean() if i + h < D else np.nan for i in range(D)]) for c in cs}
    def X(c, i): f = F[c]; return np.column_stack([np.ones(len(i)), *(np.log(f[k][i] + eps) for k in ("d1", "d7", "d30", "d90")), np.log(FM["d7"][i] + eps), np.log(FM["d30"][i] + eps)])
    tr, te = np.arange(90, cut - h), np.arange(cut, D - h)
    A = np.vstack([X(c, tr) for c in cs]); y = np.concatenate([np.log(Y[c][tr] + eps) for c in cs])
    b = np.linalg.solve(A.T @ A + 1e-3 * np.eye(A.shape[1]), A.T @ y); adj = np.exp(y - A @ b).mean()
    P = {"HAR": lambda c: np.exp(X(c, te) @ b) * adj, "last 30 days": lambda c: F[c]["d30"][te], "last 7 days": lambda c: F[c]["d7"][te], "yesterday": lambda c: F[c]["d1"][te], "EWMA": lambda c: F[c]["ewma"][te], "last 90 days": lambda c: F[c]["d90"][te]}
    S = {k: (np.mean([q(Y[c][te], f(c) + eps) for c in cs]), np.corrcoef(np.concatenate([np.log(Y[c][te] + eps) for c in cs]), np.concatenate([np.log(f(c) + eps) for c in cs]))[0, 1], np.mean([np.median(np.sqrt(Y[c][te] / (f(c) + eps))) for c in cs])) for k, f in P.items()}
    win = sum(q(Y[c][te], P["HAR"](c)) < q(Y[c][te], P["EWMA"](c) + eps) for c in cs)
    print(f"next {h}d  " + " | ".join(f"{k} loss {v[0]:.3f} corr {v[1]:.2f}" for k, v in sorted(S.items(), key=lambda x: x[1][0])), f"| HAR beats EWMA in {win}/{len(cs)} coins")
    A2 = np.vstack([X(c, np.arange(90, D - h)) for c in cs]); y2 = np.concatenate([np.log(Y[c][90:D - h] + eps) for c in cs]); b2 = np.linalg.solve(A2.T @ A2 + 1e-3 * np.eye(7), A2.T @ y2)
    out[h] = dict(coef=b2.tolist(), adj=float(np.exp(y2 - A2 @ b2).mean()), test_loss={k: round(float(v[0]), 4) for k, v in S.items()}, corr=round(float(S["HAR"][1]), 3), beats_ewma=f"{win}/{len(cs)}", train=(b.tolist(), float(adj)))
# worst dip / spike within h days, in units of forecast risk
tab = {}
for h in (1, 3, 7, 14, 30):
    b, adj = out[h].pop("train")
    def units(c, idx):
        a = H[c][-D * 24:]; f = F[c]; o = []
        for i in idx:
            s = np.sqrt(np.exp(np.array([1, *(np.log(f[k][i] + eps) for k in ("d1", "d7", "d30", "d90")), np.log(FM["d7"][i] + eps), np.log(FM["d30"][i] + eps)]) @ b) * adj * h)
            p = a[i * 24 + 23, 3]; w = a[(i + 1) * 24:(i + 1 + h) * 24]; o.append((s, -np.log(w[:, 2].min() / p) / s, np.log(w[:, 1].max() / p) / s))
        return np.array(o)
    tr = np.vstack([units(c, range(90, cut - h, 2)) for c in cs]); te = np.vstack([units(c, range(cut, D - h, 2)) for c in cs])
    qs = np.concatenate([np.arange(0, .95, .025), np.arange(.95, 1, .005), [.9975, .999]]); al = np.vstack([tr, te])
    tab[h] = dict(q=qs.round(4).tolist(), long=np.quantile(al[:, 1], qs).round(4).tolist(), short=np.quantile(al[:, 2], qs).round(4).tolist())
    line = []
    for side, col in (("long", 1), ("short", 2)):
        srt = np.sort(tr[:, col])
        for lev, bar in ((3, .32), (5, .19), (10, .09), (20, .045)):
            u = (-np.log(1 - bar) if side == "long" else np.log(1 + bar)) / te[:, 0]; pred = 1 - np.searchsorted(srt, u) / len(srt); hit = te[:, col] >= u
            line.append(f"{side} {bar:.0%}: said {pred.mean():.1%} was {hit.mean():.1%}")
            if bar in (.19, .09): out[h].setdefault("wipeout_check", []).append([side, bar, round(float(pred.mean()), 4), round(float(hit.mean()), 4), len(hit)])
    print(f"{h}d", " | ".join(line))
    lo = te[:, 0]; u = -np.log(1 - .09) / lo; pred = 1 - np.searchsorted(np.sort(tr[:, 1]), u) / len(tr); hit = te[:, 1] >= u; g = np.digitize(pred, np.quantile(pred, [.25, .5, .75]))
    print("    by risk group (10x long):", [(round(float(pred[g == k].mean()), 2), round(float(hit[g == k].mean()), 2)) for k in range(4)])
json.dump(dict(har=out, dips=tab, coins=len(cs), days=D), open(B / "justright/data/risk_model.json", "w"))
