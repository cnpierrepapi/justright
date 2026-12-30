"""Ask every kind of question on live data and print the answers. Usage: python tools/live_tour.py [out.json]"""
import json, pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
from justright.answers import Answers, Ask
from justright.market import Market
from justright.record import Diary
from justright.server import run
a = Answers(Market("cache"), Diary(":memory:")); t = time.time()
a.m.need("prices", "books", "pools", "gas", "bridges", "history", "funding_history", "safety", "lending", "context", "qwap", "wallets")
print(f"everything loaded in {time.time() - t:.0f}s, {len(a.m.f.log)} requests; problems", {k: len(v) for k, v in a.m.problems.items() if v})
Q = ["what chain has the most liquidity for my USDC/USDT swap", "is there enough liquidity for $2m USDC to USDT on arbitrum", "swap $250k USDC to USDT", "swap 2 ETH to BTC", "which chain has the most ETH liquidity", "where can I earn the most on USDC", "bridge 10k from base to arbitrum", "is USDT safe", "will BTC go up tomorrow", "where do i buy FLOOPCOIN", "where should I long $5k of ETH for 3 days", "short $20k of DOGE for 2 weeks at 5x", "best place to buy $50k of ETH, my funds are on Base", "sell $100k of LINK", "buy $1000 of BTC and keep my own keys", "is $200k of LINK too much", "how much SOL is just right if I have a $10k account and will risk 1%", "any arbitrage right now?", "arbitrage on ETH", "risk of 10x long SOL for 7 days",
     "make me a portfolio of BTC, ETH, SOL, LINK and TRX with $10,000", "best mix for the qms miners, pick 5", "what is too much on QWAP for $100", "which chain is cheapest", "what's the mood of the market now", "tell me about HYPE", "where should I long $2k of TSLA for a week", "what have you tested", "have you been right?", "is this private"]
out = {}
for q in Q:
    s = time.time()
    try: r = run(a, "ask", dict(question=q))
    except Ask as e: r = dict(answer="ASK BACK: " + str(e))
    except Exception as e:
        import traceback; traceback.print_exc(); r = dict(answer="BROKE " + repr(e))
    out[q] = r
    n = len(json.dumps(r, default=str))
    print(f"\n> {q}   [{time.time() - s:.1f}s, {n / 1000:.1f}KB]\n  {r['answer']}", ("| assumed: " + "; ".join(r["assumed"])) if r.get("assumed") else "", ("| warnings: " + "; ".join(r["warnings"])) if r.get("warnings") else "")
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "research/tour.json", "w"), indent=1, default=str)
