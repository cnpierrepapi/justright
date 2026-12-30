"""When the tool says a holding-cost gap pays (long on one venue, short on another), did it? Judged on days the forecast was not fitted on."""
import json, numpy as np, pathlib, re
B = pathlib.Path(__file__).parents[1]
s = (B / "studies/funding.py").read_text(encoding="utf-8")
exec(s[:s.index("# the venue-choice rule")].replace("__file__", "str(B / 'studies/funding.py')").replace('print(f"next', '(lambda *a: None)(f"next').replace("pathlib.Path(str(B / 'studies/funding.py')).parents[1]", "B"))
fee = {"Binance": 5, "Bybit": 5.5, "dYdX": 5, "Aster": 4, "Hyperliquid": 4.5}; bs, bf, Y, XF = keep; band = out[7]["band"]; rows = []; SL = 2.0      # 2 bps of spread and depth per trade, four trades
for t in range(cut, T - 8, 7):
    for j in range(len(coins)):
        i = [k for k in range(len(VEN)) if not np.isnan(XF[k, j, t]).any() and not np.isnan(Y[k, j, t])]
        if len(i) < 3: continue
        g = {k: ap(bf, XF[k, j, t][None, :])[0] for k in i}
        best = max(((g[b] - g[a]) * 7 / 365 * 100 - 2 * (fee[VEN[a]] + fee[VEN[b]]) - 4 * SL, a, b) for a in i for b in i if a != b)
        net, a, b = best; real = (Y[b, j, t] - Y[a, j, t]) * 7 / 365 * 100 - 2 * (fee[VEN[a]] + fee[VEN[b]]) - 4 * SL
        rows.append((t, net, net + (band[0] - band[1]) * 7 / 365 * 100, real))
R = np.array(rows); print("chances looked at", len(R), "weeks", len(set(R[:, 0])))
res = {}
for name, m in (("any", R[:, 1] > -1e9), ("tool says it pays", R[:, 1] > 0), ("says it pays by 5+ bps", R[:, 1] > 5), ("still pays in the bad case", R[:, 2] > 0)):
    x = R[m]
    if len(x) < 5: print(name, "only", len(x), "cases"); res[name] = dict(cases=int(len(x))); continue
    rg = np.random.default_rng(2); u = np.unique(x[:, 0]); bt = [np.concatenate([x[x[:, 0] == w][:, 3] for w in rg.choice(u, len(u))]).mean() for _ in range(500)]
    res[name] = dict(cases=int(len(x)), expected_bps=round(float(x[:, 1].mean()), 1), real_bps=round(float(x[:, 3].mean()), 1), range90=[round(float(q), 1) for q in np.quantile(bt, [.05, .95])], paid=round(float((x[:, 3] > 0).mean()), 2)); print(name, res[name])
d = json.load(open(B / "justright/data/funding_model.json")); d["pairs_test"] = res; json.dump(d, open(B / "justright/data/funding_model.json", "w"))
