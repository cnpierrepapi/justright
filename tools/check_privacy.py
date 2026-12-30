"""Ask very different questions on clean machines and compare everything that left. Live. First two ordinary questions, then two about QWAP."""
import concurrent.futures as cf, pathlib, re, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.answers import Answers
from justright.market import QMS_RPC, Market, load
from justright.server import run
ORDINARY = [("ask", dict(question=q)) for q in (sys.argv[1:3] if len(sys.argv) > 2 else ["where should I short $73,421 of PEPE for 9 days at 4x", "where should I long $1,250 of ETH for 2 days"])]
QWAP = [("qwap_route", dict(sell="QMS", buy="USDC", usd=73421)), ("qwap_route", dict(sell="ETH", buy="BTC", usd=1250))]
BOOK = [("qwap_book", dict(coin="QMS", paid_in="USDC", usd=73421, coin_share_pct=90)), ("qwap_book", dict(coin="BTC", paid_in="QMS", usd=1250))]
# clock-dependent numbers (times, day and block numbers) are blanked; pool range reads move with the price, so for chain servers only the server name is compared
CHAIN = {u.split("/")[2]: n for n, c in load("registry.json")["chains"].items() for u in c["rpc"]} | {QMS_RPC.split("/")[2]: "QMS"}      # a chain's main and backup connections count as one


def clean(h, p, b):
    if h in CHAIN:
        return "chain " + CHAIN[h], "", (re.search(r'"method":"(\w+)"', b) or [0, ""])[1]
    return h, re.sub(r"\d{10,13}", "T", p), "" if "eth_call" in b else re.sub(r"\d{10,13}", "T", b)


def go(q):
    a = Answers(Market(tempfile.mkdtemp()))
    r = run(a, *q)
    return r["answer"], [(h, p, b) for _, h, p, b in a.m.f.log]


def same(name, qs):
    A, B = map(go, qs)
    print(f"== {name}")
    for (ans, log), q in zip((A, B), qs):
        print(f"> {q[1]}\n  {ans[:200]}\n  {len(log)} requests to {len({h for h, *_ in log})} servers")
    x, y = ({clean(*z) for z in log} for _, log in (A, B))
    extra = sorted(x ^ y)
    print("different kinds of request:", len(extra))
    for e in extra[:12]:
        print("  ", e[0], e[1][:110], e[2][:120])
    text = " ".join(p + b for _, l in (A, B) for h, p, b in l)
    seen = [w for w in ("73421", "1250.0", "=1250&", "4x", hex(73421 * 10 ** 6)[2:].rjust(64, "0"), hex(1250 * 10 ** 6)[2:].rjust(64, "0"), hex(73421 * 10 ** 18)[2:].rjust(64, "0")) if w in text]
    print("sizes seen in any request:", seen)
    return not extra and not seen


if __name__ == "__main__":
    which = [("ordinary questions", ORDINARY), ("QWAP routes", QWAP), ("QWAP books", BOOK)]
    if "--qwap" in sys.argv:
        which = which[1:]
    sys.exit(not all([same(*w) for w in which]))
