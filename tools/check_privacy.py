"""Ask two very different questions on two clean machines and compare everything that left. Live."""
import pathlib, re, sys, tempfile, concurrent.futures as cf
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.answers import Answers
from justright.market import Market
from justright.server import run
QS = sys.argv[1:] or ["where should I short $73,421 of PEPE for 9 days at 4x", "where should I long $1,250 of ETH for 2 days"]
def go(q):
    a = Answers(Market(tempfile.mkdtemp())); r = run(a, "ask", dict(question=q)); return r["answer"], [(h, p, b) for _, h, p, b in a.m.f.log]
# clock-dependent numbers (times, day numbers) are blanked; pool range reads move with the price, so for chain servers only the server name is compared
from justright.market import load
CHAIN = {u.split("/")[2]: n for n, c in load("registry.json")["chains"].items() for u in c["rpc"]}      # a chain's main and backup connections count as one
clean = lambda h, p, b: ("chain " + CHAIN[h], "", "") if h in CHAIN else (h, re.sub(r"\d{10,13}", "T", p), "" if "eth_call" in b else re.sub(r"\d{10,13}", "T", b))
A, B = map(go, QS)
for (ans, log), q in zip((A, B), QS): print(f"> {q}\n  {ans}\n  {len(log)} requests to {len({h for h, *_ in log})} servers")
x, y = ({clean(*z) for z in log} for _, log in (A, B))
extra = sorted(x ^ y); print("different kinds of request:", len(extra)); [print("  ", e[0], e[1][:110], e[2][:80]) for e in extra[:12]]
text = " ".join(p + b for _, l in (A, B) for h, p, b in l); print("sizes or leverage seen in any request:", [w for w in ("73421", "1250.0", "=1250&", "4x", "654321", hex(654321)[2:], hex(654321 * 10 ** 6)[2:], hex(1250 * 10 ** 6)[2:].rjust(64, "0")) if w in text])
sys.exit(bool(extra))
