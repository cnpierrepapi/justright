"""Plain words in, the right question out. No AI model involved: fixed rules, so the same words always mean the same thing.
It always reports how it understood you, so an agent can correct it."""
import re
from . import sources as src

NAMES = {"bitcoin": "BTC", "ether": "ETH", "ethereum": "ETH", "solana": "SOL", "ripple": "XRP", "dogecoin": "DOGE", "cardano": "ADA", "tron": "TRX", "avalanche": "AVAX", "chainlink": "LINK", "hyperliquid token": "HYPE", "litecoin": "LTC", "polkadot": "DOT", "uniswap": "UNI",
         "arbitrum token": "ARB", "optimism token": "OP", "zcash": "ZEC", "bittensor": "TAO", "gold": "GOLD", "silver": "SILVER", "tesla": "TSLA", "nvidia": "NVDA", "s&p 500": "SP500", "s&p": "SP500", "pepe": "PEPE", "sui": "SUI", "aave": "AAVE", "pendle": "PENDLE", "worldcoin": "WLD", "lido": "LDO", "ethena": "ENA", "ondo": "ONDO"}
# words that are also tickers: only count them when written in capitals or with a $
WORDS = set("A I IN ON TO IT IS OR AT BE BY DO GO IF ME MY NO OF SO UP US WE AN AS AM ONE ALL ANY ARE CAN FOR GET HOW LOW MAX NOT NOW OUT PUT THE TOO TOP USE WAY WHO WHY YOU BIG BUY DAY FAR NEW OLD SEE SET BEST BOTH CASH COIN COST DEEP EACH FAST FEE FEES FIND FROM GAS GAP GOOD HALF HIGH HOLD JUST KEEP LAST LESS LIKE LONG LOOK MAKE MAY MIX MORE MOST MOVE MUCH NEAR NEED NEXT ONLY OPEN OVER PAY PLAY POOL PRICE RATE REAL RISK SAFE SAY SELL SHORT SIDE SIZE SOME SPOT STAY SWAP TAKE THAN THAT THEN THERE THEY THIS TIME TRADE TRY TWO TURN VERY WANT WEEK WELL WHAT WHEN WHERE WHICH WILL WITH WORK WORTH YEAR YOUR ACT ADD AGO ASK BASE BID BOT CHAIN CHEAP COULD DAYS DOES EDGE EVEN EVER FULL GIVE HAVE HERE HUGE IDEA INTO KIND KNOW LEND LOAN MANY MARKET MINE MONEY MONTH NAME OFF ORDER OTHER OWN PER POINT RIGHT RUN SAME SEND SMALL SOON STILL SURE TELL THING THINK THREE TODAY UNDER UNTIL VS WAIT WAS WEEKS WERE WOULD DOLLARS DOLLAR USD USDC USDT K M X D H W POSITION AGENT SIGNAL SIGNALS ACROSS HOUR HOURS ARB LINK SUI OP ONDO NEAR DOT UNI".split())
MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mil": 1e6, "million": 1e6, "bn": 1e9, "b": 1e9, "billion": 1e9}
CHAINS = {"ethereum": "Ethereum", "mainnet": "Ethereum", "base": "Base", "arbitrum": "Arbitrum", "optimism": "Optimism", "unichain": "Unichain", "ink": "Ink", "polygon": "Polygon", "bnb chain": "BNB Chain", "bsc": "BNB Chain", "avalanche": "Avalanche", "hyperevm": "HyperEVM", "monad": "Monad", "world chain": "World Chain", "linea": "Linea", "sonic": "Sonic", "plasma": "Plasma", "berachain": "Berachain", "mantle": "Mantle"}


def coins_in(text, known):
    """Tickers in the order they appear. known: every ticker we have a price for."""
    low, found = text.lower(), {}
    for w, c in NAMES.items():
        for m in re.finditer(rf"(?<![\w$]){re.escape(w)}(?!\w)", low):
            after = low[max(0, m.start() - 12):m.start()]
            if c in ("ETH", "AVAX") and re.search(r"\b(on|from|to|chain)\s+$", after) and w in ("ethereum", "avalanche"):
                continue                        # 'on ethereum' is a chain
            found.setdefault(m.start(), c)
    for m in re.finditer(r"\$?[A-Za-z][A-Za-z0-9]{1,11}\b", text):
        w = m.group(0)
        t, loud = w.lstrip("$").upper(), w.startswith("$") or w.isupper()
        if t in CHAINS_UP and re.search(r"\b(on|from|to|chain)\s+$", low[max(0, m.start() - 12):m.start()]):
            continue
        if t in ("WETH", "WBTC", "CBBTC"):
            t = {"WETH": "ETH"}.get(t, "BTC")
        if t in ("USDC", "USDT", "USD") or t not in known:
            continue
        if t in src.BASKET or t in src.STOCKS:
            if loud or t not in WORDS:
                found.setdefault(m.start(), t)
        elif loud and t not in WORDS:
            found.setdefault(m.start(), t)
    return list(dict.fromkeys(found[i] for i in sorted(found)))


CHAINS_UP = {k.upper() for k in CHAINS}


DOLLARS = {"usdc": "USDC", "usdt": "USDT", "usdt0": "USDT", "tether": "USDT", "dai": "DAI", "usds": "USDS", "usde": "USDE", "pyusd": "PYUSD", "fdusd": "FDUSD", "usd1": "USD1", "gho": "GHO", "crvusd": "CRVUSD", "rlusd": "RLUSD", "eurc": "EURC"}
KNOWN_WORDS = set("QMS QWAP QSWAP ARBS EVM SVM DEX CEX DEXS L1 L2 L2S APY APR TVL USD USDC USDT NFT AI MCP HRP CVAR QUBO OK PNL BPS HTTP API LP LPS KYC US UK EU EUR GBP".split())


def spots(text, known):
    """Every coin named, dollars included, as [(where in the text, coin)]."""
    out, low = [], text.lower()
    for m in re.finditer(r"(?<![\w$])[$]?([a-z0-9]{3,6})(?!\w)", low):
        if m.group(1) in DOLLARS:
            out.append((m.start(), DOLLARS[m.group(1)]))
    for c in coins_in(text, known):
        words = [c.lower(), *[w for w, x in NAMES.items() if x == c], *({"ETH": ["weth"], "BTC": ["wbtc", "cbbtc"]}.get(c, []))]
        at = [m.start() for w in words for m in re.finditer(rf"(?<!\w){re.escape(w)}(?!\w)", low)]
        out.append((min(at) if at else 0, c))
    return sorted(dict.fromkeys(out))


def strangers(text, known):
    """Things that look like tickers but that I have no price for."""
    return [w for w in dict.fromkeys(re.findall(r"\$?\b[A-Z][A-Z0-9]{2,9}\b", text)) if (t := w.lstrip("$")) not in known and t not in WORDS and t not in KNOWN_WORDS and t not in CHAINS_UP and t.lower() not in DOLLARS and t.lower() not in NAMES and t not in ("WETH", "WBTC", "CBBTC") and not text.isupper()]


def money(text, price=None):
    """Dollar amount: $5k, 5,000 usd, 2 million dollars, or '2 ETH' through price(coin)."""
    t = text.lower().replace(",", "")
    unit = r"(k|thousand|mm|mil|million|m|bn|billion|b)?\b"
    m = re.search(r"\$\s*(\d+(?:\.\d+)?)\s*" + unit, t) or re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s*" + unit + r"\s*(?:usd|usdc|usdt|dollars?|bucks)\b", t)
    if m:
        return float(m.group(1)) * MULT.get(m.group(2) or "", 1)
    if price:
        for m in re.finditer(r"(?<![\w.$])(\d+(?:\.\d+)?)\s*(k|thousand)?\s*([a-z]{2,10})\b", t):
            w = NAMES.get(m.group(3), m.group(3).upper())
            if m.group(3) not in ("days", "day", "weeks", "week", "hours", "hour", "months", "month", "times", "year", "years") and w in src.BASKET and price(w):
                return float(m.group(1)) * MULT.get(m.group(2) or "", 1) * price(w)
    m = re.search(r"(?<![\w.$])(\d+(?:\.\d+)?)\s*(k|thousand|mil|million|m)\b(?!\w)", t)
    return float(m.group(1)) * MULT[m.group(2)] if m else None


def days_in(text):
    t = text.lower()
    m = re.search(r"\b(\d+(?:\.\d+)?)[\s-]*(minute|min|hour|hr|day|week|month|year|h|d|w)s?\b", t) or re.search(r"\b(an?|one|two|three|four|six|couple of|few)[\s-]+(minute|hour|day|week|month|year)s?\b", t)
    if m:
        n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "couple of": 2, "few": 3}.get(m.group(1)) or float(m.group(1))
        return max(0.04, n * {"minute": 1 / 1440, "min": 1 / 1440, "hour": 1 / 24, "hr": 1 / 24, "h": 1 / 24, "day": 1, "d": 1, "week": 7, "w": 7, "month": 30, "year": 365}[m.group(2)])
    return {True: 1}.get(bool(re.search(r"\b(today|overnight|tonight|tomorrow)\b", t))) or (7 if "this week" in t or "next week" in t else 30 if "this month" in t or "next month" in t else None)


CH = "|".join(sorted(CHAINS, key=len, reverse=True))


def pair(t, named):
    """Which coin is given up and which is wanted. named: [(place, coin)] in order."""
    cs = list(dict.fromkeys(c for _, c in named))
    if len(cs) < 2:
        return None
    a, b = cs[:2]
    between = t[named[0][0]:next(i for i, c in named if c == b)]
    if re.search(r"\b(buy|get|want|receive|acquire)\b", t[:named[0][0]]) and re.search(r"\b(for|with|using|from)\b", between):
        return b, a                             # "get USDT for my USDC"
    return a, b


def _funds(t):
    """The chain the money is on now, if the text says so."""
    m = re.search(rf"(?:funds?|money|usdc|usdt|cash|dollars|sitting|i am|i'm|am|have it|capital)\s+(?:is |are |on |sitting |currently )*on ({CH})\b", t) or re.search(rf"\bfrom ({CH})\b", t)
    return CHAINS[m.group(1)] if m else None


def chains_in(t):
    """Chains named as places, not words that happen to match ('base rate', 'ink')."""
    out = []
    for m in re.finditer(rf"\b({CH})\b", t):
        before, after = t[max(0, m.start() - 14):m.start()], t[m.end():m.end() + 10]
        if re.search(r"(\b(on|in|at|to|from|between|and|or|compare|vs|via|using|onto|into)|[,/])\s+$", before) or re.match(r"\s+(chain|network|mainnet|and|vs|or)\b", after):
            if not re.match(r"\s+(rate|case|price|fee)\b", after):
                out.append(CHAINS[m.group(1)])
    return list(dict.fromkeys(out))


def parse(text, known, price=None):
    """-> (question name, arguments, notes about what was assumed). The name is None when I should ask back instead of guess."""
    raw, notes = str(text)[:600], []
    t = " " + re.sub(r"\s+", " ", raw.lower()) + " "
    has = lambda p: re.search(p, t) is not None
    named = spots(" " + re.sub(r"\s+", " ", raw) + " ", known)
    cs, dollars = coins_in(raw, known), list(dict.fromkeys(c for _, c in named if c in DOLLARS.values()))
    odd, places = strangers(raw, known), chains_in(t)
    a = {}
    usd, d = money(raw, price), days_in(raw)
    lev = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s*x\b(?!\s*\*)", t) or re.search(r"leverage (?:of )?(\d+(?:\.\d+)?)", t)
    acct = re.search(r"(?:account|portfolio|bankroll|capital|i have|we have|total)\D{0,18}(\$?\s*\d[\d,.]*\s*(?:k|m|million|thousand)?)", t)
    pct = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)", t)
    side = "short" if has(r"\bshort(ing)?\b") else "long" if has(r"\blong\b(?! (time|term|run|do|will|does|is|can))|\bleverage|\bperps?\b|\bfutures\b") or lev else "sell" if has(r"\bsell(ing)?\b|\bdump\b|\bexit\b|\bget out\b") else "buy" if has(r"\bbuy(ing)?\b|\bbid\b|\bspot\b|\bacquire\b|\bget (some|into)\b") else None
    liquid = has(r"\b(liquid(ity)?|deepest|deep|depth|room)\b")
    turn = has(r"\b(swap(ping|s)?|convert(ing)?|exchange (my|some|\$?\d)|change (my|some|\$?\d)|turn (my|some|\$?\d)|switch|trade (my|some|\$?\d[\d,.]*k?( of)?) ?\w+ (for|to|into))\b")
    two = pair(t, named)
    slash = two and re.fullmatch(r"\S+?\s*(/|->|-)\s*", t[named[0][0]:next(i for i, c in named if c == [c for c in dict.fromkeys(c for _, c in named)][1])])
    route = re.search(rf"\bfrom ({CH})\b.{{0,30}}?\b(?:to|into|onto) ({CH})\b", t) or re.search(rf"\b({CH}) (?:to|->|into) ({CH})\b", t)

    if has(r"\bqwap\b|\bqswap\b|\bqms\b") and not has(r"\bmix\b|\bportfolio\b|\bqubo\b"):
        q = "qwap"
    elif has(r"\b(predict|price target|go(es|ing)? (up|down|to the moon)|moon|pump|crash (soon|today|tomorrow)|will .{1,30} (rise|fall|hit|reach|double))\b") and not has(r"\b(arb|risk|how far|chance)"):
        return None, {}, ["I don't guess where prices go: none of the timing signals I tested worked."]
    elif has(r"\bqubo\b") or has(r"\b(mix|portfolio|allocat\w*|weights?|basket|diversif\w*|split (my|our|it|the|this|between|across)|how much of each)\b"):
        q = "mix"
    elif has(r"\barb(s|itrage)?\b|\bprice (gap|difference)s?\b|\bfunding gaps?\b|\bfree money\b|\bmispric"):
        q = "arbitrage"
    elif route and has(r"\b(bridge|bridging|move|moving|send|transfer|get)\b") or has(r"\bbridg(e|ing)\b") and route:
        q = "bridge"
    elif has(r"\b(yields?|earn(ing)?|lend(ing)?|borrow(ing)?|apy|apr|interest( rates?)?|supply rate|deposit rate)\b") and not side:
        q = "rates"
    elif two and (turn or len(dollars) > 1 or liquid or (slash and not side) or (not side and re.search(r"\b(for|to|into|against|vs)\b|/|->", t[named[0][0]:named[-1][0]]) and set(two) & set(DOLLARS.values()))) or turn and named or liquid and named and not side:
        q = "swap"
    elif has(r"\b(too much|too big|just right|how (big|much|large)|what size|max(imum)? size|position size|size (of|for|should)|depth|liquidity|slippage|price impact|how many)\b") and not has(r"how much (does|would|will|is|do) (it|gas|the)"):
        q = "size"
    elif has(r"\b(scored?|track record|diary|been right|how (good|accurate) are you)\b"):
        q = "record"
    elif has(r"\b(evidence|tested|proof|proven|back ?tests?|which signals|signals? work|does it work)\b"):
        q = "evidence"
    elif has(r"\b(data sources?|which sources|feeds?|privacy|private|what do you (check|cover))\b"):
        q = "sources"
    elif has(r"\b(risk|risky|liquidat\w*|wiped? out|volatil\w*|swings?|drawdown|how far (can|could)|safe leverage|what leverage|stop loss|worst case|lose (everything|it all|all|my)|rekt|blow up|closed out)\b"):
        q = "risk"
    elif has(r"\b(which|what|best|cheapest) (chain|network|l2)s?\b") and not side and not cs or has(r"\b(gas|bridge|bridging)\b") and not side:
        q = "chains"
    elif has(r"\b(where|which|best (offer|price|place|venue|exchange|chain)|cheapest|venue|route|(which|what) (chain|venue|exchange|place|network)|take (a|the|this|my) (position|trade))\b") and (cs or side or has(r"\b(offer|position|trade|venue)\b")) or (side and cs):
        q = "where"
    elif has(r"\b(fear|greed|macro|mood|sentiment|vix|market (doing|today|like|now)|background|stablecoins?)\b") and not cs:
        q = "background"
    elif cs or dollars and has(r"\b(safe|peg(ged)?|depeg(ged|ging)?|supply|price|backed|trust)\b"):
        q = "coin"
    else:
        return None, {}, [f"I have no price for {', '.join(odd[:3])}." if odd else f"I'm not sure what you want to know about {dollars[0]}." if dollars else "I could not tell what you are asking."]

    if q in ("where", "size", "risk", "coin", "arbitrage"):
        if cs:
            a["asset"] = cs[0]
            if len(cs) > 1:
                notes.append(f"you named {', '.join(cs[:5])}; I answered for {cs[0]} only")
        elif q == "coin" and dollars:
            a["asset"] = dollars[0]
        elif q != "arbitrage" or odd:           # never swap in a coin that was not asked about
            return None, {}, [f"I have no price for {', '.join(odd[:3])}." if odd else f"{dollars[0]} is a dollar coin; which coin do you want it for?" if dollars else "Which coin? You did not name one."]
        if dollars and q in ("where", "size") and side != "buy":
            notes.append("USDC and USDT are counted as the same dollar here; ask 'swap' to change one into the other")
    if odd and q not in ("evidence", "record", "sources"):
        notes.append(f"I have no price for {', '.join(odd[:3])}, so I left it out")
    if q == "swap":
        if two:
            a["sell"], a["buy"] = two
            rest = [c for c in dict.fromkeys(c for _, c in named) if c not in two]
            if rest:
                notes.append(f"you also named {', '.join(rest[:3])}; I answered for {two[0]} to {two[1]} only")
        else:
            c = named[0][1]
            a["sell"], a["buy"] = (c, "USDT" if c == "USDC" else "USDC") if c in DOLLARS.values() or re.search(rf"\b(from|my|out of)\b[^.]{{0,20}}{re.escape(c.lower())}", t) else ("USDC", c)
            notes.append(f"you named only {c}, so I used {a['sell']} to {a['buy']}")
        a["rank"] = "deepest" if liquid else "cheapest" if usd or has(r"\b(cheap(est)?|cost|best (rate|price|offer|place))\b") else "deepest"
        if usd:
            a["usd"] = usd
        elif a["rank"] == "cheapest":
            notes.append("no amount named, so I priced $10,000")
        if pct:
            a["max_cost_pct"] = float(pct.group(1))
        if has(r"\b(chain|network|l2|on.?chain|dex|pool)s?\b") or places:
            a["only"] = "chain"
        elif has(r"\b(cex|centrali[sz]ed|exchanges)\b"):
            a["only"] = "exchange"
    if q == "rates":
        a["asset"] = (dollars or cs or ["USDC"])[0]
        if not dollars and not cs:
            notes.append("no coin named, so I used USDC")
    if q == "bridge":
        a["from_chain"], a["to_chain"] = CHAINS[route.group(1)], CHAINS[route.group(2)]
        if usd:
            a["usd"] = usd
        else:
            notes.append("no amount named, so I used $1,000")
    if places and q in ("swap", "where", "size", "chains"):
        only = [c for c in places if not (q == "where" and c == _funds(t))]
        if only:
            a["chains"] = only
    elif places and q in ("arbitrage", "risk", "coin", "rates"):
        notes.append(f"I looked everywhere, not only at {' and '.join(places)}")
    if q == "chains" and not cs:
        notes.append("no coin named, so I compared the cost of buying ETH")
    if q == "where":
        a["side"] = side or "long"
        if not side:
            notes.append("no direction named, so I assumed going long")
        if usd:
            a["usd"] = usd
        else:
            notes.append("no amount named, so I used $1,000")
        if side in ("long", "short", None) and not d:
            notes.append("no holding time named, so I used 7 days")
        if lev:
            a["leverage"] = float(lev.group(1))
        if _funds(t):
            a["funds_on"] = _funds(t)
        if has(r"\b(own|hold|keep) (my|the|your) (own )?keys\b|\bself.custod\w*|\bnon.custodial\b|\bno (cex|kyc)\b"):
            a["only"] = "own_keys"
        elif has(r"\b(on.?chain|dex(es)?|which chain|what chain)\b") or [c for c in places if c != a.get("funds_on")]:
            a["only"] = "chain"
            if a["side"] in ("long", "short") and (lev or a["side"] == "short"):
                a["only"] = "own_keys"
        elif has(r"\b(perps?|futures|funding)\b"):
            a["only"] = "futures"
    if q == "size":
        a["side"] = side or "buy"
        if acct:
            a["account_usd"] = money("$" + acct.group(1).replace("$", "").strip())
            if usd == a["account_usd"]:
                usd = None
        if usd:
            a["usd"] = usd
        if pct:
            a["risk_pct" if has(r"\b(risk|lose|losing|loss)\b") else "max_cost_pct"] = float(pct.group(1))
    if q == "risk":
        a["side"] = "short" if side == "short" else "long"
        if lev:
            a["leverage"] = float(lev.group(1))
    if q in ("where", "size", "risk", "arbitrage") and d:
        a["days"] = d
    if q == "arbitrage" and usd:
        a["usd"] = usd
    if q in ("qwap", "chains") and usd:
        a["usd"] = usd
    if q == "chains" and cs:
        a["asset"] = cs[0]
    if q == "qwap" and pct:
        a["max_cost_pct"] = float(pct.group(1))
    if q == "mix":
        if len(cs) > 1:
            a["coins"] = cs
        elif cs:
            notes.append("one coin is not a mix, so I used my whole basket")
        if usd:
            a["usd"] = usd
        if has(r"\bqubo\b|\bqms\b|\bminers?\b"):
            a["qubo"] = True
        m = re.search(r"\b(?:pick|choose|best) (\d+)\b", t)
        if m:
            a["pick"], a["qubo"] = int(m.group(1)), True
        if pct:
            a["max_each_pct"] = float(pct.group(1))
        if has(r"\bhrp\b|hierarchical"):
            a["method"] = "hrp"
        elif has(r"\bcvar\b|bad days?|crash"):
            a["method"] = "min_cvar"
        elif has(r"\bequal\b"):
            a["method"] = "equal"
    return q, a, notes
