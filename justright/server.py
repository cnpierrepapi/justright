"""The plug for AI agents: an MCP server over standard input and output, using only the standard library.

Speaks the current protocol (2026-07-28, no handshake) and the older ones that open with 'initialize'.
It has no accounts, no wallet keys, and no tool that can trade, sign or send anything. When an always-on copy is running
(run.py), messages are passed on to it, so many agents share one reader.
"""
import inspect, json, sys, threading, concurrent.futures as cf
from . import __version__
from .answers import Answers, Ask
from .ask import parse
from .past import TABLES
from .watch import WHAT

NEW, OLD = ["2026-07-28"], ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
V = "io.modelcontextprotocol/"
S = lambda d, **k: dict(type="string", description=d, **k)
N = lambda d, **k: dict(type="number", description=d, **k)
B = lambda d: dict(type="boolean", description=d)
COIN = S("Ticker, for example ETH, BTC, SOL, TSLA, GOLD")
LIVE = B("Default false, which keeps the question private. True lets the tool ask servers about this exact coin (and, for 'where', this size), so they can see it. Use it for coins outside the fixed basket, or for a final price check before trading on a chain.")
ON = dict(type="array", items=dict(type="string"), description="Only look at these chains, for example ['Base', 'Arbitrum']. Leave out for all 17")
LIST = lambda d: dict(type="array", items=dict(type="string"), description=d)
KIND = dict(type="array", items=dict(type="string", enum=["crypto", "stock", "index", "commodity", "fx", "pre-ipo"]), description="Kinds of market to keep. 'stock' is single companies, 'index' is stock indexes and funds (S&P 500, ETFs), 'pre-ipo' is private companies. People who say 'stock perps' usually mean stock and index together")
QCOIN = lambda d: S(d, enum=["QMS", "USDC", "USDT", "ETH", "BTC"])
PLACE = S("on_chain keeps venues where you hold your own keys, exchange keeps the others. Default all", enum=["all", "on_chain", "exchange"])
TOOLS = [
    # the fixed-rule reader: only for the command line's offline mode, never shown to agents, who understand people better than it does
    ("ask", "Ask in plain words", "Fixed rules, offline.", dict(question=S("The question", maxLength=600)), ["question"]),
    ("markets", "List and rank any group of markets", "Every futures market on 20 venue feeds (about 7,000: crypto, stocks, indexes, commodities, currencies, pre-IPO), last 24 hours. Filter by kind, coin, venue or on-chain only; group by venue, chain, coin or kind; rank by volume, open positions, funding, fee or number of markets. Use it for 'which venue or chain is biggest for X', 'what is most traded', 'where is funding highest', 'who lists X'.", dict(kinds=KIND, coins=LIST("Tickers to keep"), venues=LIST("Venues to keep; part of a name works, 'hyperliquid' covers all its markets"), where=PLACE, group_by=S("What each row should be. Default venue", enum=["market", "venue", "chain", "coin", "kind"]), sort=S("Default volume", enum=["volume", "open_positions", "funding", "fee", "markets"]), smallest_first=B("Rank from the bottom, for example most negative funding"), min_day_volume_usd=N("Leave out quiet markets"), limit=dict(type="integer", description="Rows. Default 15", minimum=1, maximum=60)), []),
    ("history", "Volume over past days", "Daily dollar volume over the past 2 to 90 full days for a group of futures markets, by venue, chain or coin, with the trend. Use it whenever the question names a period ('last two months', 'since November', 'is it growing'). Past order book depth is not available anywhere for free; this is the nearest honest stand-in.", dict(kinds=KIND, coins=LIST("Tickers to keep"), venues=LIST("Venues to keep; part of a name works"), where=PLACE, group_by=S("Default venue", enum=["venue", "chain", "coin"]), days=dict(type="integer", description="How many past days. Default 60", minimum=2, maximum=90), limit=dict(type="integer", description="Rows. Default 12", minimum=1, maximum=40)), []),
    ("depth", "Compare order book depth", "How much you could trade at once on each futures venue right now before the price moves by a set amount, on the same fixed set of markets everywhere: 30 big coins, or 18 well-known stocks and funds. This is the true test of liquidity today.", dict(kinds=KIND, coins=LIST("Tickers to keep"), venues=LIST("Venues to keep; part of a name works"), where=PLACE, price_move_pct=N("How far the average price may move, in percent. Default 0.1", minimum=0.005, maximum=5)), []),
    ("where", "Where to take a position", "Best place right now to buy, sell, go long or go short one coin or stock: compares 20 futures feeds, 9 spot exchanges and pools on 17 chains, with fees, depth at your size, expected holding cost, gas and bridging.", dict(asset=COIN, side=S("What you want to do", enum=["buy", "sell", "long", "short"]), usd=N("Position size in dollars", minimum=10), days=N("How long you expect to hold", minimum=0.04, maximum=365), leverage=N("Leverage, 1 for none", minimum=1, maximum=200), funds_on=S("Chain your dollars are on now, so bridging is counted"), only=S("Limit the places", enum=["futures", "exchange", "chain", "own_keys"]), chains=ON, live=LIVE), ["asset", "side", "usd"]),
    ("swap", "Change one coin into another", "Where to turn one coin into another, dollar coins included (USDC to USDT, ETH to BTC). Ranks 17 chains and 9 exchanges by how much they can take ('deepest', use this for liquidity questions) or by cost at your size ('cheapest').", dict(sell=S("Coin you have, for example USDC"), buy=S("Coin you want, for example USDT"), usd=N("Size in dollars", minimum=1), rank=S("What matters most", enum=["deepest", "cheapest"]), max_cost_pct=N("Cost limit used to measure room, in percent. Default 0.05 between dollars, 0.5 otherwise"), only=S("Limit the places", enum=["chain", "exchange"]), chains=ON, live=LIVE), ["sell", "buy"]),
    ("size", "Too much or just right", "How big a trade each place can take before it costs too much, and what size suits your account.", dict(asset=COIN, side=S("Direction", enum=["buy", "sell", "long", "short"]), max_cost_pct=N("Most you will pay one way, in percent. Default 0.1"), usd=N("A size to check"), account_usd=N("Your whole account in dollars, to size the risk"), risk_pct=N("Most of the account you would lose in a 1-in-20 bad stretch, in percent. Default 2"), days=N("How long you expect to hold"), include=S("A place to list even when it is not among the eight deepest"), chains=ON, live=LIVE), ["asset"]),
    ("arbitrage", "Is there arbitrage", "Whether any price gap or holding-cost gap pays after every cost. Usually says no. Leave asset out to scan everything.", dict(asset=COIN, usd=N("Size in dollars. Default 5000"), days=N("Holding time for holding-cost gaps. Default 7"), live=LIVE), []),
    ("risk", "How risky is it", "How far a coin is likely to move, and the chance of being closed out at each leverage.", dict(asset=COIN, side=S("Direction", enum=["long", "short"]), days=N("Holding time in days. Default 7"), leverage=N("Leverage to check"), live=LIVE), ["asset"]),
    ("mix", "How much of each", "The calmest mix of coins under a cap, from risk only, compared openly with an equal split and with just holding BTC. Can write the job in the yes/no puzzle format QMS miners solve.", dict(coins=dict(type="array", items=dict(type="string"), description="Tickers. Leave out for the whole basket"), method=S("How to build it", enum=["min_variance", "hrp", "inverse_risk", "min_cvar", "equal"]), max_each_pct=N("Most in one coin, in percent. Default 25, or more when there are fewer than 8 coins"), usd=N("Dollars to split"), qubo=B("Also write the QMS puzzle"), pick=dict(type="integer", description="How many coins the puzzle should pick")), []),
    ("qwap", "QWAP: every pool on QMS", "The whole of QWAP, the exchange on the QMS testnet, at a glance: each known pool's price, its fair price, how far off it is and where it usually is an hour later, the largest sensible trade each way, who bought and sold in the last hour, and whether any round trip inside QWAP pays. QSWAP means QWAP.", dict(usd=N("A size to check"), max_cost_pct=N("Most you will pay in percent. Default 1")), []),
    ("qwap_book", "QWAP: one pool as an order book, and what to quote", "One pair on QWAP written as an order book (how many dollars trade up to each price, both sides), its fair price, its likely price in an hour, and the buy and sell prices a bot could quote that beat the pool and still leave a cushion. Use it for pricing, limit orders and market making on QMS.", dict(coin=QCOIN("The coin being priced"), paid_in=QCOIN("The coin it is paid in. Default USDC"), usd=N("Quote for this size only"), coin_share_pct=N("How much of your money is already in the coin, 0 to 100. Default 50. Above 50 the quotes lean towards selling", minimum=0, maximum=100)), ["coin"]),
    ("qwap_route", "QWAP: best way to swap", "Best route for a swap on QWAP between QMS, USDC, USDT, ETH and BTC: through up to three pools, split or not, with the amount to expect, the least to accept, and whether waiting an hour usually helps.", dict(sell=QCOIN("Coin you have"), buy=QCOIN("Coin you want"), usd=N("Size in dollars. Default 100", minimum=0.01), max_loss_pct=N("How far below the expected amount you would still accept, in percent. Default 0.5")), ["sell", "buy"]),
    ("watch", "Tell me when", "Wait for a number to cross a line, for example 'tell me when ETH goes under $1,500' or 'when QMS on QWAP is more than 0.45% cheap' (what=qwap_gap, coin=QMS, below=-0.45). Meanings: " + "; ".join(f"{k}: {v}" for k, v in WHAT.items()) + ". Then call 'alerts' with wait_seconds to hear about it.", dict(what=S("The number to watch", enum=list(WHAT)), above=N("Go off when it rises past this"), below=N("Go off when it falls past this"), coin=S("Ticker"), paid_in=S("The other coin, for the swap and QWAP ones"), place=S("Venue, for funding"), side=S("long or short for position_cost, buy or sell for room", enum=["long", "short", "buy", "sell"]), usd=N("Trade size in dollars"), days=N("How long to keep watching. Default 7", minimum=0.01, maximum=30), note=S("A note to yourself, returned with the alert", maxLength=200)), ["what"]),
    ("alerts", "What has gone off", "Alerts from your watches, plus every live watch and its latest number. Pass the last 'next_after' as 'after' to get only new ones, and 'wait_seconds' to hold the call open until something happens.", dict(after=dict(type="integer", description="Only alerts after this number", minimum=0), wait_seconds=N("Wait up to this long for the next alert, 50 at most", minimum=0, maximum=50)), []),
    ("unwatch", "Stop watching", "Remove one watch by its number.", dict(watch=dict(type="integer", description="The watch's number", minimum=1)), ["watch"]),
    ("past", "What it was before", "Looks back in this machine's own hourly record: order book depth, prices, holding costs, open positions, volume, QWAP pools and gas. It only goes back to the day the tool was first left running, and says so. For volume before that use 'history'.", dict(what=S("What to look up", enum=list(TABLES)), coin=COIN, place=S("Venue, chain or QWAP pool; part of a name works"), day_utc=S("One day, like 2026-12-30"), days=dict(type="integer", description="Or the last so many days. Default 30", minimum=1, maximum=3650)), ["what"]),
    ("coin", "Everything on one coin", "Price, volume, open positions, holding costs, depth by chain, risk, lending rates, options and on-chain numbers for one coin.", dict(asset=COIN, live=LIVE), ["asset"]),
    ("rates", "Earn or borrow", "Best lending and borrowing rates for one coin across chains, with the 30-day average.", dict(asset=S("Ticker, for example USDC or ETH")), ["asset"]),
    ("bridge", "Move dollars between chains", "Cost, time and instant limit for moving USDC from one chain to another.", dict(from_chain=S("Chain the money is on"), to_chain=S("Chain you want it on"), usd=N("Amount in dollars", minimum=1)), ["from_chain", "to_chain"]),
    ("chains", "Compare chains", "Gas, buying cost, bridging cost, safety rating, hacks and dollar rates for 17 chains.", dict(usd=N("Trade size in dollars. Default 1000"), asset=COIN, chains=ON), []),
    ("background", "Market background", "Fear and greed, dollar rate, stock fear, options, stablecoins, on-chain numbers and Solana. Context only: none of it predicted Bitcoin in tests.", {}, []),
    ("evidence", "What was tested", "Every test behind these answers, including what failed.", {}, []),
    ("record", "Was it right", "Scores this tool's own past calls against what really happened.", {}, []),
    ("sources", "Data health and privacy", "Which data sources are answering, how old the data is, and what leaves this machine.", {}, []),
]
HELP = "Private market answers for trading agents. You read the person's question; these tools supply the numbers. Combine them: for example 'best chain for stock perps over two months' is 'history' for the period plus 'depth' for today, both with kinds stock and index. 'markets', 'history' and 'depth' cover whole groups; 'where', 'swap', 'size', 'risk', 'rates', 'bridge' and 'arbitrage' answer one specific thing. The first call can take up to 40 seconds while markets load. For QMS: 'qwap' is the overview of its exchange, 'qwap_book' prices one pool and suggests quotes, 'qwap_route' finds the best swap. 'watch' and 'alerts' are for 'tell me when'; 'past' looks up this machine's own hourly record. Nothing here can trade: it only reads markets, and keeps its notes on this machine. Pass on anything marked INCOMPLETE, missing or untested. Estimates, not financial advice."


def tool_list():
    return [dict(name=n, title=t, description=d, inputSchema=dict(type="object", properties=p, required=q, additionalProperties=False), annotations=dict(readOnlyHint=n not in ("watch", "unwatch"), destructiveHint=False, idempotentHint=n != "watch", openWorldHint=True)) for n, t, d, p, q in TOOLS if n != "ask"]


SCHEMA = {n: (p, q) for n, _, _, p, q in TOOLS}


def check(name, args):
    """Reject anything that does not match the published schema, with a message the agent can act on."""
    props, req = SCHEMA[name]
    if not isinstance(args, dict):
        raise Ask("arguments must be an object")
    for k in args:
        if k not in props:
            raise Ask(f"'{str(k)[:40]}' is not an option here. Options: {', '.join(props) or 'none'}.")
    for k in req:
        if args.get(k) in (None, ""):
            raise Ask(f"'{k}' is missing.")
    out = {}
    for k, v in args.items():
        s = props[k]
        if v is None:
            continue
        t = s["type"]
        ok = {"string": isinstance(v, str), "number": isinstance(v, (int, float)) and not isinstance(v, bool) and v == v, "integer": isinstance(v, int) and not isinstance(v, bool), "boolean": isinstance(v, bool), "array": isinstance(v, list) and len(v) <= 60 and all(isinstance(z, str) for z in v)}[t]
        if not ok:
            raise Ask(f"'{k}' must be a {t}.")
        if "enum" in s and v not in s["enum"]:
            raise Ask(f"'{k}' must be one of: {', '.join(s['enum'])}.")
        if t in ("number", "integer") and (v < s.get("minimum", -1e18) or v > s.get("maximum", 1e18)):
            raise Ask(f"'{k}' must be between {s.get('minimum', 0):g} and {s.get('maximum', 1e18):g}.")
        out[k] = v
    return out


def run(answers, name, args):
    """One question, checked, answered. Raises Ask with a helpful message if the question is wrong."""
    args = check(name, args)
    if name != "ask":
        return answers.name_gaps(name, args, getattr(answers, name)(**args))
    answers.m.need("prices")
    known = answers.m.g("prices").get("fair", {})
    q, a, notes = parse(args["question"], known, answers.m.price)
    if not q:
        raise Ask((notes[0] + " " if notes else "") + "I can answer things like: 'which chain has the most USDC/USDT liquidity', 'where should I buy $5k of ETH', 'is $200k of LINK too much', 'any arbitrage', 'risk of 5x long SOL for a week', 'mix of BTC ETH SOL', 'QWAP pools'.")
    a = {k: v for k, v in a.items() if k in inspect.signature(getattr(answers, q)).parameters}
    res = answers.name_gaps(q, a, getattr(answers, q)(**a))
    return dict(answer=res.pop("answer"), understood_as=dict(question=q, **a), assumed=notes, **res)


class Server:
    def __init__(self, answers, out=None):
        self.a, self.out, self.lock = answers, out or sys.stdout, threading.Lock()
        self.pool, self.gone, self.live = cf.ThreadPoolExecutor(4), set(), set()

    def send(self, m):
        with self.lock:
            self.out.write(json.dumps(m, separators=(",", ":"), allow_nan=False, default=str) + "\n")
            self.out.flush()

    def fail(self, i, code, msg, data=None, send=None):
        (send or self.send)(dict(jsonrpc="2.0", id=i, error=dict(code=code, message=msg, **({"data": data} if data else {}))))

    def once(self, line):
        """One message in, its answer out (None for a notice). For callers that wait, such as the local web door."""
        got = []
        self.handle(line, got.append)
        return got[0] if got else None

    def handle(self, line, back=None):
        """back: where the answer goes, for one caller that is waiting. Without it, answers are written out as they are ready."""
        fail = (lambda *a: self.fail(*a, send=back)) if back else self.fail
        try:
            m = json.loads(line)
        except ValueError:
            return fail(None, -32700, "not valid JSON")
        if not isinstance(m, dict) or m.get("jsonrpc") != "2.0" or not isinstance(m.get("method"), str):
            return fail(m.get("id") if isinstance(m, dict) else None, -32600, "not a valid request")
        k, i, p = m["method"], m.get("id"), m.get("params") or {}
        if not isinstance(p, dict):
            return fail(i, -32602, "params must be an object")
        if "id" not in m:                       # a notice, no answer expected
            if k == "notifications/cancelled":
                rid = p.get("requestId")
                if isinstance(rid, (str, int)) and rid in self.live:
                    self.gone.add(rid)
            return
        if not isinstance(i, (str, int)) or isinstance(i, bool):
            return fail(None, -32600, "id must be text or a whole number")
        meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
        ver = meta.get(V + "protocolVersion")
        modern = ver is not None
        if modern and ver not in NEW:
            return fail(i, -32022, "Unsupported protocol version", dict(supported=NEW + OLD, requested=str(ver)[:40]))
        info = dict(name="justright", title="Just Right", version=__version__)
        done = lambda r, ttl=None: (back or self.send)(dict(jsonrpc="2.0", id=i, result={**({"resultType": "complete"} if modern else {}), **r, **({"ttlMs": ttl, "cacheScope": "public"} if modern and ttl else {})}))
        if k == "initialize":
            want = p.get("protocolVersion")
            return done(dict(protocolVersion=want if want in OLD else OLD[0], capabilities=dict(tools={}), serverInfo=info, instructions=HELP))
        if k == "server/discover":
            return done(dict(supportedVersions=NEW + OLD, capabilities=dict(tools={}), _meta={V + "serverInfo": info}, instructions=HELP), 3600000)
        if k == "ping":
            return done({})
        if k == "tools/list":
            return done(dict(tools=tool_list()), 3600000)
        if k != "tools/call":
            return fail(i, -32601, f"unknown method")
        name = p.get("name")
        if name not in SCHEMA:
            return fail(i, -32602, "unknown tool. Tools: " + ", ".join(SCHEMA))
        if back:
            return self.call(i, name, p.get("arguments") or {}, done, False)
        self.live.add(i)
        self.pool.submit(self.call, i, name, p.get("arguments") or {}, done)

    def call(self, i, name, args, done, shared=True):
        try:
            res, bad = run(self.a, name, args), False
        except Ask as e:
            res, bad = dict(error=str(e)), True
        except Exception as e:                  # never leak a stack trace into an agent's context
            print(f"{name}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            res, bad = dict(error=f"Something broke while working that out ({type(e).__name__}). Nothing was traded or sent."), True
        self.live.discard(i) if shared else None
        if shared and i in self.gone:
            self.gone.discard(i)
            return
        try:
            done(dict(content=[dict(type="text", text=json.dumps(res, separators=(",", ":"), allow_nan=False, default=str))], structuredContent=res, isError=bad))
        except ValueError:
            done(dict(content=[dict(type="text", text='{"error":"the answer held a number that is not a number"}')], isError=True))

    def serve(self, lines=None, wait=False):
        for line in lines or sys.stdin:
            line = line.strip()
            if line:
                self.handle(line)
        self.pool.shutdown(wait=wait, cancel_futures=not wait)


class Out:
    """Standard output, one whole message at a time, whoever is writing."""
    def __init__(self):
        self.lock = threading.Lock()

    def write(self, t):
        with self.lock:
            sys.stdout.write(t)
            sys.stdout.flush()

    def flush(self):
        pass


def main(warm=True):
    from . import run as running
    from .market import HOME, Market
    from .record import Diary
    for s in (sys.stdin, sys.stdout):
        s.reconfigure(encoding="utf-8", newline="\n") if s is sys.stdout else s.reconfigure(encoding="utf-8")
    out, made = Out(), []

    def own(warm):
        """This copy's own reader, made only when it is needed."""
        a = Answers(Market(), Diary(HOME / "diary.db"))

        def ready():
            try:
                a.m.f.tidy()
                a.m.need("prices", "books", "pools", "gas", "bridges", "history", "funding_history", "safety", "lending", "context", "qwap", "qwap_flow")
                a.paper_calls()
                a.keep_diary()
            except Exception as e:
                print(f"warm-up: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        if warm:
            threading.Thread(target=ready, daemon=True).start()
        made.append(Server(a, out))
        return made[0]
    lines, r, first = iter(sys.stdin.readline, ""), running.find(), threading.Lock()
    if r:                                       # one copy is already on: share it, and start instantly

        def alone(line):
            with first:
                s = made[0] if made else own(False)
            s.handle(line)
        running.pass_on(r, lines, out.write, alone)
        for s in made:
            s.pool.shutdown(wait=False, cancel_futures=True)
    else:
        own(warm).serve(lines)
    import os
    for s in made:                              # let a diary write finish, then stop at once even if a download is still running
        s.a.d.lock.acquire(timeout=10)
        s.a.d.db.close()
    sys.stdout.flush()
    os._exit(0)
