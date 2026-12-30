"""Every feed, what it gives, and how to read it. All free, all keyless, all whole lists unless marked 'basket'.

'basket' feeds are per-coin on the server side, so we always ask for the same fixed basket, whatever the question was.
Nothing here ever returns free text from a feed: only numbers, and names that are on our own lists.
"""
import re, time

HL = "https://api.hyperliquid.xyz/info"

# Taker fees in hundredths of a percent, entry level. ok=True: read from the venue's own page or API on 29 or 30 Dec 2026.
# Orderly's depends on which app you trade through, so it stays unconfirmed.
FEES = {
    "Hyperliquid": (4.5, True), "Hyperliquid trade.xyz": (0.9, True), "Hyperliquid entropy.io": (0.9, True), "Hyperliquid paragon": (0.9, True), "Binance": (5.0, True), "Bybit": (5.5, True), "OKX": (5.0, True), "Bitget": (6.0, True), "Gate": (7.5, True), "KuCoin": (6.0, True),
    "Kraken Futures": (5.0, True), "dYdX": (5.0, True), "Lighter": (0.0, True), "Aster": (4.0, True), "Paradex": (2.0, True), "Extended": (3.5, True), "Pacifica": (4.0, True), "Backpack": (5.0, True), "Orderly": (6.0, False), "GMX": (6.0, True),
    "Binance spot": (10.0, True), "Coinbase spot": (60.0, True), "Kraken spot": (80.0, True), "OKX spot": (10.0, True), "Bybit spot": (10.0, True), "KuCoin spot": (10.0, True), "Gate spot": (20.0, True), "Bitget spot": (20.0, True), "MEXC spot": (5.0, True),
}
ONCHAIN = {"Hyperliquid", "Hyperliquid trade.xyz", "Hyperliquid entropy.io", "Hyperliquid paragon", "dYdX", "Lighter", "Aster", "Paradex", "Extended", "Pacifica", "Orderly", "GMX"}       # you keep your own keys

ALIAS = {"XBT": "BTC", "XDG": "DOGE", "RNDR": "RENDER", "MATIC": "POL", "XAU": "GOLD", "XAG": "SILVER", "BEAMX": "BEAM", "TONCOIN": "TON", "GOOG": "GOOGL", "WBTC": "BTC*", "STETH": "ETH*"}
_PRE = re.compile(r"^(1000000|100000|10000|1000|1M)(?=[A-Z])")


def coin(raw, k_prefix=False):
    """Exchange symbol -> (our name, how many coins one unit stands for). None if it is not a plain symbol."""
    if raw is None:
        return None, 1.0
    s, m = str(raw).strip(), 1.0
    if k_prefix and len(s) > 2 and s[0] == "k" and s[1:].isupper():
        s, m = s[1:], 1e3
    s = s.upper()
    g = _PRE.match(s)
    if g:
        m = {"1M": 1e6}.get(g.group(1)) or float(g.group(1))
        s = s[g.end():]
    s = ALIAS.get(s, s)
    return (s, m) if re.fullmatch(r"[A-Z0-9]{1,15}", s) else (None, 1.0)


def num(x, d=None):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else d
    except (TypeError, ValueError):
        return d


def _perp(venue, sym, mark, rate, hours, index=None, oi=None, vol=None, bid=None, ask=None, fee=None, k=False):
    """One futures market. rate: paid by longs per `hours`. oi, vol: dollars."""
    c, m = coin(sym, k)
    mark, rate = num(mark), num(rate)
    if not c or not mark or mark <= 0 or rate is None or not hours or abs(rate) > 0.1:
        return None
    f = lambda x: num(x) / m if num(x) else None
    return dict(venue=venue, coin=c, mark=mark / m, index=f(index), bid=f(bid), ask=f(ask), funding=rate / hours * 8760 * 100, hours=hours, oi=num(oi), vol=num(vol), fee=fee, sym=str(sym), mult=m)


def _spot(venue, sym, quote, bid, ask, last, vol):
    c, m = coin(sym)
    b, a, l = num(bid), num(ask), num(last)
    if not c or "*" in c or not (l or (a and b)):
        return None
    if a and b and (a < b or a > b * 1.2):
        return None
    return dict(venue=venue, coin=c, quote=quote, bid=b / m if b else None, ask=a / m if a else None, last=(l or (a + b) / 2) / m, vol=num(vol), sym=str(sym), mult=m)


def _split(s, quotes=("USDT", "USDC", "USD")):
    for q in quotes:
        if s.endswith(q) and len(s) > len(q):
            return s[:-len(q)].rstrip("-_"), q
    return None, None


# ---------------------------------------------------------------- futures: whole lists
def p_binance(d, host="Binance"):
    pre, info, tick = d
    hrs = {x["symbol"]: x.get("fundingIntervalHours") or 8 for x in info or []}
    vol = {x["symbol"]: x.get("quoteVolume") for x in tick or []}
    for x in pre:
        c, q = _split(x["symbol"], ("USDT",))
        if c:
            yield _perp(host, c, x["markPrice"], x["lastFundingRate"], hrs.get(x["symbol"], 8), x["indexPrice"], None, vol.get(x["symbol"]))


def p_aster(d):
    return p_binance(d, "Aster")


def p_bybit(d):
    for x in d[0]["result"]["list"]:
        c, q = _split(x["symbol"], ("USDT",))
        if c and x.get("fundingRate"):
            yield _perp("Bybit", c, x["markPrice"], x["fundingRate"], num(x.get("fundingIntervalHour"), 8), x["indexPrice"], x["openInterestValue"], x["turnover24h"], x["bid1Price"], x["ask1Price"])


def p_okx(d):
    fund, tick, oi = ({x["instId"]: x for x in (y or {"data": []})["data"]} for y in d)
    for i, x in fund.items():
        if i.endswith("-USDT-SWAP") and i in tick:
            t = tick[i]
            h = (num(x.get("nextFundingTime"), 0) - num(x.get("fundingTime"), 0)) / 3.6e6
            yield _perp("OKX", i.split("-")[0], t["last"], x["fundingRate"], h if 0.9 < h < 25 else 8, None, oi.get(i, {}).get("oiUsd"), num(t["volCcy24h"], 0) * num(t["last"], 0), t["bidPx"], t["askPx"])


def p_bitget(d):
    h = {x["symbol"]: num(x["fundingRateInterval"], 8) for x in d[1]["data"]} if d[1] else {}
    for x in d[0]["data"]:
        c, q = _split(x["symbol"], ("USDT",))
        if c:
            yield _perp("Bitget", c, x["markPrice"] or x["lastPr"], x["fundingRate"], h.get(x["symbol"], 8), x["indexPrice"], num(x["holdingAmount"], 0) * num(x["lastPr"], 0), x["usdtVolume"], x["bidPr"], x["askPr"])


def p_gate(d):
    v = {x["contract"]: x for x in d[1] or []}
    for x in d[0]:
        if x["name"].endswith("_USDT") and not x.get("in_delisting"):
            t, q = v.get(x["name"], {}), num(x["quanto_multiplier"], 0)
            y = _perp("Gate", x["name"][:-5], x["mark_price"], x["funding_rate"], num(x["funding_interval"], 28800) / 3600, x["index_price"], num(t.get("total_size"), 0) * q * num(x["mark_price"], 0), t.get("volume_24h_settle"), t.get("highest_bid"), t.get("lowest_ask"), num(x.get("taker_fee_rate"), 0) * 1e4 or None)
            if y:
                y["lot"] = q                    # coins in one contract
            yield y


def p_kucoin(d):
    for x in d[0]["data"]:
        if x["quoteCurrency"] == "USDT" and not x.get("isInverse") and x.get("fundingFeeRate") is not None:
            y = _perp("KuCoin", x["baseCurrency"], x["markPrice"], x["fundingFeeRate"], num(x.get("currentFundingRateGranularity") or x.get("fundingRateGranularity"), 28800000) / 3.6e6, x["indexPrice"], num(x["openInterest"], 0) * num(x["multiplier"], 0) * num(x["markPrice"], 0), x["turnoverOf24h"], None, None, num(x["takerFeeRate"], 0) * 1e4)
            if y:
                y["lot"] = num(x["multiplier"], 0)
            yield y


def p_hyperliquid(d, venue="Hyperliquid"):
    for u, x in zip(d[0][0]["universe"], d[0][1]):
        if u.get("isDelisted") or not x.get("markPx"):
            continue
        n = u["name"].split(":")[-1]
        b, a = x.get("impactPxs") or (None, None)
        # deployer markets: 0.9 is the top of the published growth-mode range, 9.0 the usual rate when growth mode is off
        fee = None if venue == "Hyperliquid" else (0.9 if u.get("growthMode") == "enabled" else 9.0)
        r = _perp(venue, n, x["markPx"], x["funding"], 1, x["oraclePx"], num(x["openInterest"], 0) * num(x["markPx"], 0), x["dayNtlVlm"], b, a, fee, venue == "Hyperliquid")
        if r:
            r["sym"] = u["name"]
        yield r


def builder(venue):
    """Markets that outside teams run on Hyperliquid: mostly stocks, indexes and commodities."""
    return lambda d: p_hyperliquid(d, venue)


def p_dydx(d):
    for k, x in d[0]["markets"].items():
        if x["status"] == "ACTIVE" and k.endswith("-USD"):
            yield _perp("dYdX", k[:-4], x["oraclePrice"], x["nextFundingRate"], 1, x["oraclePrice"], num(x["openInterest"], 0) * num(x["oraclePrice"], 0), x["volume24H"])


def p_lighter(d):
    r = {x["market_id"]: x["rate"] for x in d[0]["funding_rates"] if x["exchange"] == "lighter"}
    for x in d[1]["order_book_details"]:
        if x["status"] == "active" and x["market_id"] in r:
            y = _perp("Lighter", x["symbol"], x["last_trade_price"], r[x["market_id"]], 8, None, num(x.get("open_interest"), 0) * num(x["last_trade_price"], 0), x.get("daily_quote_token_volume"), None, None, num(x["taker_fee"], 0) * 1e4)
            if y:
                y["sym"] = str(x["market_id"])
            yield y


def p_paradex(d):
    for x in d[0]["results"]:
        if x["symbol"].endswith("-USD-PERP") and x.get("funding_rate"):
            yield _perp("Paradex", x["symbol"][:-9], x["mark_price"], x["funding_rate"], num(x.get("funding_interval_minutes"), 480) / 60, x["underlying_price"], num(x["open_interest"], 0) * num(x["mark_price"], 0) / 2, x["volume_24h"], x["bid"], x["ask"], None, True)


def p_extended(d):
    for x in d[0]["data"]:
        if x["type"] == "PERPETUAL" and x["status"] == "ACTIVE" and x["name"].endswith("-USD"):
            m = x["marketStats"]
            y = _perp("Extended", x["name"][:-4].replace("_24_5", ""), m["markPrice"], m["fundingRate"], 1, m["indexPrice"], m["openInterest"], m["dailyVolume"], m["bidPrice"], m["askPrice"], None if x.get("category") == "Crypto" else 1.5)
            if y:
                y["sym"] = x["name"][:-4]
            yield y


def p_backpack(d):
    v = {x["symbol"]: x for x in d[1] or []}
    o = {x["symbol"]: x["openInterest"] for x in d[2] or []}
    for x in d[0]:
        s = x["symbol"]
        if s.endswith("_USDC_PERP"):
            yield _perp("Backpack", s[:-10], x["markPrice"], x["fundingRate"], 1, x["indexPrice"], num(o.get(s), 0) * num(x["markPrice"], 0), v.get(s, {}).get("quoteVolume"), k=True)


def p_pacifica(d):
    for x in d[0]["data"]:
        yield _perp("Pacifica", x["symbol"], x["mark"], x["next_funding"], 1, x["oracle"], num(x["open_interest"], 0) * num(x["mark"], 0), x["volume_24h"], k=True)


GMX = "https://arbitrum-api.gmxinfra.io/"
GMX_VOLUME = "https://gmx.squids.live/gmx-synthetics-arbitrum:prod/api/graphql"
_ADDR = re.compile(r"0x[0-9a-fA-F]{40}")


def gmx_volume():
    """Asks for the last 24 hours, starting on a whole hour so the same question is sent all hour."""
    return GMX_VOLUME, {"query": "{ positionsVolume(where:{timestamp:%d}){ market volume } }" % (int(time.time() // 3600) * 3600 - 86400)}


def p_gmx(d):
    """GMX has no order book: a pool takes the other side at the outside price. Longs and shorts each pay their own rate here, borrowing included."""
    px = {x["tokenAddress"].lower(): (int(x["minPrice"]), int(x["maxPrice"])) for x in d[1]}
    dec = {x["address"].lower(): int(x["decimals"]) for x in d[2]["tokens"]}
    try:
        vol = {x["market"].lower(): int(x["volume"]) / 1e30 for x in d[3]["data"]["positionsVolume"]}
    except (TypeError, KeyError, ValueError, IndexError):
        vol = None
    best, sums = {}, {}
    for m in d[0]["markets"]:
        sym, t = str(m["name"]).split("/")[0], [str(m[k]).lower() for k in ("indexToken", "longToken", "shortToken")]
        if not m["isListed"] or str(m["name"]).startswith("SWAP-ONLY") or any(a not in px for a in t) or t[0] not in dec or not _ADDR.fullmatch(str(m["marketToken"])):
            continue
        free = tuple(int(m["availableLiquidity" + k]) / 1e30 for k in ("Long", "Short"))
        s = sums.setdefault(sym, [0.0, 0.0])
        s[0] += (int(m["openInterestLong"]) + int(m["openInterestShort"])) / 1e30
        s[1] += (vol or {}).get(m["marketToken"].lower(), 0)
        if sym not in best or sum(free) > sum(best[sym][1]):
            best[sym] = m, free, t
    for sym, (m, free, t) in best.items():
        p = sum(px[t[0]]) / 2 / 10 ** (30 - dec[t[0]])
        r = _perp("GMX", sym, p, int(m["netRateLong"]) / 1e30 / 8760, 1, p, sums[sym][0], sums[sym][1] if vol is not None else None)
        if r:
            r.update(short_pays=int(m["netRateShort"]) / 1e30 * 100, gmx=dict(market=m["marketToken"].lower(), prices=[v for a in t for v in px[a]], free=free))
            yield r


def p_orderly(d):
    for x in d[0]["data"]["rows"]:
        if x["status"] == "ACTIVE" if "status" in x else True:
            yield _perp("Orderly", x["symbol"].split("_")[1], x["mark_price"], x["est_funding_rate"], 8, x["index_price"], num(x["open_interest"], 0) * num(x["mark_price"], 0), x["24h_amount"])


def p_krakenf(d):
    for x in d[0]["tickers"]:
        if x.get("tag") == "perpetual" and x["symbol"].upper().startswith("PF_") and not x.get("suspended") and x.get("fundingRate") is not None and num(x.get("markPrice")):
            n = x["pair"].split(":")[0]
            y = _perp("Kraken Futures", n[:-1] if len(n) > 2 and n[-1] == "x" and n[:-1].isupper() else n, x["markPrice"], num(x["fundingRate"], 0) / num(x["markPrice"]), 1, x.get("indexPrice"), num(x.get("openInterest"), 0) * num(x["markPrice"], 0), x.get("volumeQuote"), x.get("bid"), x.get("ask"))
            if y:
                y["sym"] = x["symbol"].upper()[3:-3]
            yield y


# ---------------------------------------------------------------- spot: whole lists
def s_generic(venue, rows, sym, bid, ask, last, vol, quotes=("USDT", "USDC", "USD")):
    for x in rows:
        c, q = _split(x[sym], quotes)
        if c:
            yield _spot(venue, c, q, x.get(bid), x.get(ask), x.get(last), x.get(vol))


def s_kraken(d):
    for k, x in d[0]["result"].items():
        if ":" in k:
            continue
        c, q = _split(k, ("ZUSD", "USDT", "USDC", "USD"))
        if c:
            c = c[1:] if len(c) == 4 and c[0] == "X" and q == "ZUSD" else c
            yield _spot("Kraken spot", c, "USD" if q == "ZUSD" else q, x["b"][0], x["a"][0], x["c"][0], num(x["v"][1], 0) * num(x["c"][0], 0))


def s_coinbase(d):
    for x in d[0]["products"]:
        if x["quote_currency_id"] == "USD" and not x["is_disabled"] and x["status"] == "online":
            yield _spot("Coinbase spot", x["base_currency_id"], "USD", None, None, x["price"], num(x["volume_24h"], 0) * num(x["price"], 0))


SPOT = {
    "Binance spot": (["https://data-api.binance.vision/api/v3/ticker/24hr"], lambda d: s_generic("Binance spot", d[0], "symbol", "bidPrice", "askPrice", "lastPrice", "quoteVolume", ("USDT", "USDC"))),
    "Coinbase spot": (["https://api.coinbase.com/api/v3/brokerage/market/products?product_type=SPOT"], s_coinbase),
    "Kraken spot": (["https://api.kraken.com/0/public/Ticker"], s_kraken),
    "OKX spot": (["https://www.okx.com/api/v5/market/tickers?instType=SPOT"], lambda d: s_generic("OKX spot", d[0]["data"], "instId", "bidPx", "askPx", "last", "volCcy24h")),
    "Bybit spot": (["https://api.bybit.com/v5/market/tickers?category=spot"], lambda d: s_generic("Bybit spot", d[0]["result"]["list"], "symbol", "bid1Price", "ask1Price", "lastPrice", "turnover24h", ("USDT", "USDC"))),
    "KuCoin spot": (["https://api.kucoin.com/api/v1/market/allTickers"], lambda d: s_generic("KuCoin spot", d[0]["data"]["ticker"], "symbol", "buy", "sell", "last", "volValue")),
    "Gate spot": (["https://api.gateio.ws/api/v4/spot/tickers"], lambda d: s_generic("Gate spot", d[0], "currency_pair", "highest_bid", "lowest_ask", "last", "quote_volume")),
    "Bitget spot": (["https://api.bitget.com/api/v2/spot/market/tickers"], lambda d: s_generic("Bitget spot", d[0]["data"], "symbol", "bidPr", "askPr", "lastPr", "usdtVolume")),
    "MEXC spot": (["https://api.mexc.com/api/v3/ticker/24hr"], lambda d: s_generic("MEXC spot", d[0], "symbol", "bidPrice", "askPrice", "lastPrice", "quoteVolume")),
}
PERP = {
    "Binance": (["https://fapi.binance.com/fapi/v1/premiumIndex", "https://fapi.binance.com/fapi/v1/fundingInfo", "https://fapi.binance.com/fapi/v1/ticker/24hr"], p_binance),
    "Bybit": (["https://api.bybit.com/v5/market/tickers?category=linear"], p_bybit),
    "OKX": (["https://www.okx.com/api/v5/public/funding-rate?instId=ANY", "https://www.okx.com/api/v5/market/tickers?instType=SWAP", "https://www.okx.com/api/v5/public/open-interest?instType=SWAP"], p_okx),
    "Bitget": (["https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES", "https://api.bitget.com/api/v2/mix/market/current-fund-rate?productType=USDT-FUTURES"], p_bitget),
    "Gate": (["https://api.gateio.ws/api/v4/futures/usdt/contracts", "https://api.gateio.ws/api/v4/futures/usdt/tickers"], p_gate),
    "KuCoin": (["https://api-futures.kucoin.com/api/v1/contracts/active"], p_kucoin),
    "Kraken Futures": (["https://futures.kraken.com/derivatives/api/v3/tickers"], p_krakenf),
    "Hyperliquid": ([(HL, {"type": "metaAndAssetCtxs"})], p_hyperliquid),
    "Hyperliquid trade.xyz": ([(HL, {"type": "metaAndAssetCtxs", "dex": "xyz"})], builder("Hyperliquid trade.xyz")),
    "Hyperliquid entropy.io": ([(HL, {"type": "metaAndAssetCtxs", "dex": "io"})], builder("Hyperliquid entropy.io")),
    "Hyperliquid paragon": ([(HL, {"type": "metaAndAssetCtxs", "dex": "para"})], builder("Hyperliquid paragon")),
    "dYdX": (["https://indexer.dydx.trade/v4/perpetualMarkets"], p_dydx),
    "Lighter": (["https://mainnet.zklighter.elliot.ai/api/v1/funding-rates", "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"], p_lighter),
    "Aster": (["https://fapi.asterdex.com/fapi/v1/premiumIndex", "https://fapi.asterdex.com/fapi/v1/fundingInfo", "https://fapi.asterdex.com/fapi/v1/ticker/24hr"], p_aster),
    "Paradex": (["https://api.prod.paradex.trade/v1/markets/summary?market=ALL"], p_paradex),
    "Extended": (["https://api.starknet.extended.exchange/api/v1/info/markets"], p_extended),
    "Pacifica": (["https://api.pacifica.fi/api/v1/info/prices"], p_pacifica),
    "Backpack": (["https://api.backpack.exchange/api/v1/markPrices", "https://api.backpack.exchange/api/v1/tickers", "https://api.backpack.exchange/api/v1/openInterest"], p_backpack),
    "Orderly": (["https://api.orderly.org/v1/public/futures"], p_orderly),
    "GMX": ([GMX + "markets/info", GMX + "prices/tickers", GMX + "tokens", gmx_volume], p_gmx),
}

# ---------------------------------------------------------------- order books: the fixed basket
# Two places have no plain address for a book. Orderly hands its books out on a public stream; GMX's own contract quotes a list of sizes.
ORDERLY = "https://ws-evm.orderly.org/ws/stream/OqdphuyCtYWxwzhxyLLjOWNdFP7sQt8RPWzmb5xY"        # the public visitor's address from Orderly's own guide
GMX_READER, GMX_STORE = "0xfA26cBb46e2614609406de08CA1Dc7f70a684184", "0xFD70de6b91282D8017aA4E741e9Ae325CAb992d8"
GMX_SIZES = [1e3, 1e4, 5e4, 2e5, 1e6, 3e6, 1e7, 3e7]
GMX_FEE = {True: 4.0, False: 6.0}               # less when the trade makes longs and shorts more even
_ba = lambda d: (d["bids"], d["asks"])
_hl_ask = lambda s: [(HL, {"type": "l2Book", "coin": s}), (HL, {"type": "l2Book", "coin": s, "nSigFigs": 4})]      # 20 exact levels, then 20 rounded ones further out


def hl_cost(body):
    """Hyperliquid's own price list: 1,200 points a minute per visitor."""
    return {"l2Book": 2, "allMids": 2, "candleSnapshot": 22}.get((body or {}).get("type"), 20)


def _hl_read(near, far):
    out = []
    for i, up in ((0, False), (1, True)):
        a, b = near["levels"][i], far["levels"][i] if far else []
        edge = float(a[-1]["px"]) if a else 0
        out.append(a + [x for x in b if (float(x["px"]) > edge if up else float(x["px"]) < edge)])
    return out


def _px(d, p="price", q="size"):
    return [[x[p], x[q]] for x in d]


BOOKS = {
    "Binance": (lambda s: f"https://fapi.binance.com/fapi/v1/depth?symbol={s}USDT&limit=500", _ba),
    "Bybit": (lambda s: f"https://api.bybit.com/v5/market/orderbook?category=linear&symbol={s}USDT&limit=500", lambda d: (d["result"]["b"], d["result"]["a"])),
    "OKX": (lambda s: f"https://www.okx.com/api/v5/market/books?instId={s}-USDT-SWAP&sz=400", lambda d: _ba(d["data"][0])),
    "Bitget": (lambda s: f"https://api.bitget.com/api/v2/mix/market/merge-depth?productType=USDT-FUTURES&symbol={s}USDT&limit=max", lambda d: _ba(d["data"])),
    "Gate": (lambda s: f"https://api.gateio.ws/api/v4/futures/usdt/order_book?contract={s}_USDT&limit=300", lambda d: ([[x["p"], x["s"]] for x in d["bids"]], [[x["p"], x["s"]] for x in d["asks"]])),
    "Hyperliquid": (_hl_ask, _hl_read),
    "Hyperliquid trade.xyz": (_hl_ask, _hl_read),
    "Hyperliquid entropy.io": (_hl_ask, _hl_read),
    "Hyperliquid paragon": (_hl_ask, _hl_read),
    "Lighter": (lambda s: f"https://mainnet.zklighter.elliot.ai/api/v1/orderBookOrders?market_id={s}&limit=250", lambda d: ([[x["price"], x["remaining_base_amount"]] for x in d["bids"]], [[x["price"], x["remaining_base_amount"]] for x in d["asks"]])),
    "dYdX": (lambda s: f"https://indexer.dydx.trade/v4/orderbooks/perpetualMarket/{s}-USD", _ba),
    "Aster": (lambda s: f"https://fapi.asterdex.com/fapi/v1/depth?symbol={s}USDT&limit=500", _ba),
    "Extended": (lambda s: f"https://api.starknet.extended.exchange/api/v1/info/markets/{s}-USD/orderbook", lambda d: ([[x["price"], x["qty"]] for x in d["data"]["bid"]], [[x["price"], x["qty"]] for x in d["data"]["ask"]])),
    "Kraken Futures": (lambda s: f"https://futures.kraken.com/derivatives/api/v3/orderbook?symbol=PF_{s}USD", lambda d: _ba(d["orderBook"])),
    "KuCoin": (lambda s: f"https://api-futures.kucoin.com/api/v1/level2/depth100?symbol={s}USDTM", lambda d: _ba(d["data"])),
    "Paradex": (lambda s: f"https://api.prod.paradex.trade/v1/orderbook/{s}-USD-PERP?depth=100", _ba),
    "Pacifica": (lambda s: f"https://api.pacifica.fi/api/v1/book?symbol={s}&agg_level=10", lambda d: (_px(d["data"]["l"][0], "p", "a"), _px(d["data"]["l"][1], "p", "a"))),
    "Backpack": (lambda s: f"https://api.backpack.exchange/api/v1/depth?symbol={s}_USDC_PERP", _ba),
    "Gate spot": (lambda s: f"https://api.gateio.ws/api/v4/spot/order_book?currency_pair={s}_USDT&limit=200", _ba),
    "KuCoin spot": (lambda s: f"https://api.kucoin.com/api/v1/market/orderbook/level2_100?symbol={s}-USDT", lambda d: _ba(d["data"])),
    "Bitget spot": (lambda s: f"https://api.bitget.com/api/v2/spot/market/orderbook?symbol={s}USDT&limit=150", lambda d: _ba(d["data"])),
    "MEXC spot": (lambda s: f"https://api.mexc.com/api/v3/depth?symbol={s}USDT&limit=1000", _ba),
    "Binance spot": (lambda s: f"https://data-api.binance.vision/api/v3/depth?symbol={s}USDT&limit=1000", _ba),
    "Coinbase spot": (lambda s: f"https://api.coinbase.com/api/v3/brokerage/market/product_book?product_id={s}-USD&limit=500", lambda d: _ba(d["pricebook"])),
    "Kraken spot": (lambda s: f"https://api.kraken.com/0/public/Depth?pair={s}USD&count=500", lambda d: _ba(next(iter(d["result"].values())))),
    "OKX spot": (lambda s: f"https://www.okx.com/api/v5/market/books?instId={s}-USDT&sz=400", lambda d: _ba(d["data"][0])),
    "Bybit spot": (lambda s: f"https://api.bybit.com/v5/market/orderbook?category=spot&symbol={s}USDT&limit=200", lambda d: (d["result"]["b"], d["result"]["a"])),
}
CLOCK = "https://data-api.binance.vision/api/v3/ticker/bookTicker"       # every Binance price at once, read again and again while the rest loads
OKX_SIZES = "https://www.okx.com/api/v5/public/instruments?instType=SWAP"

# ---------------------------------------------------------------- what kind of thing each market is
KIND_FEEDS = {"Binance": "https://fapi.binance.com/fapi/v1/exchangeInfo", "Aster": "https://fapi.asterdex.com/fapi/v1/exchangeInfo", "OKX": OKX_SIZES, "Bybit": "https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000",
              "Gate": "https://api.gateio.ws/api/v4/futures/usdt/contracts", "KuCoin": "https://api-futures.kucoin.com/api/v1/contracts/active", "Extended": "https://api.starknet.extended.exchange/api/v1/info/markets"}
KINDS = ("crypto", "stock", "index", "commodity", "fx", "pre-ipo")
_KIND = {"EQUITY": "stock", "HK_EQUITY": "stock", "KR_EQUITY": "stock", "TW_EQUITY": "stock", "CN_EQUITY": "stock", "COMMODITY": "commodity", "FX": "fx", "PREMARKET": "pre-ipo", "COIN": "crypto", "INDEX": "crypto",
         "STOCK": "stock", "STOCKS": "stock", "ETF": "index", "FOREX": "fx", "METALS": "commodity", "METAL": "commodity", "COMMODITIES": "commodity", "INDICES": "index", "ETF/INDEX": "index", "PRE-MARKET": "pre-ipo", "3": "stock", "4": "commodity", "1": "crypto"}
_FIXED = {c: "index" for c in "SP500 SPX500 US500 SPY QQQ XYZ100 NDX NAS100 US100 USTECH100 DJI US30 KR200 JP225 HK50 IWM EWY EWJ EWT XLE URA SOXL SOXS TQQQ SQQQ KORU NVDL TSLL SMH DRAM MAG7 OTHERS".split()} | {c: "commodity" for c in "GOLD SILVER XPT XPD PLATINUM PALLADIUM COPPER HG CL WTI BRENT BRENTOIL USOIL NATGAS NG ALUMINIUM ALUMINUM URANIUM CORN WHEAT PAXG XAUT".split()} | {c: "fx" for c in "EUR GBP JPY AUD NZD CHF CAD KRW MXN BRL TRY EURUSD GBPUSD USDJPY DXY".split()} | {c: "pre-ipo" for c in "ANT ANTH ANTHROP ANTHROPIC OAI OPENAI SPACEX UNITREE".split()}


def kinds(feeds):
    """Majority vote of the exchanges that label their markets. -> {coin: kind}"""
    votes = {}

    def vote(raw, k):
        c, _ = coin(str(raw).replace("_24_5", ""))
        k = _KIND.get(str(k).upper())
        if c and k:
            votes.setdefault(c, []).append(k)
    for v, d in feeds.items():
        try:
            if v == "Binance":
                for x in d["symbols"]:
                    vote(x["baseAsset"], x["underlyingType"])
            elif v == "Aster":
                for x in d["symbols"]:
                    t = x.get("underlyingSubType") or []
                    if "pre-launch" in t and "STOCK" in t:
                        vote(x["baseAsset"], "PREMARKET")
                    else:
                        vote(x["baseAsset"], next((k for k in ("ETF", "STOCK", "Commodities") if k in t), ""))
            elif v == "OKX":
                for x in d["data"]:
                    vote(x["instId"].split("-")[0], x.get("instCategory"))
            elif v == "Bybit":
                for x in d["result"]["list"]:
                    vote(x["baseCoin"], x.get("symbolType") or "COIN")
            elif v == "Gate":
                for x in d:
                    vote(x["name"].split("_")[0], x.get("contract_type") or "COIN")
            elif v == "KuCoin":
                for x in d["data"]:
                    vote(x["baseCurrency"], x.get("assetClass") or "COIN")
            else:
                for x in d["data"]:
                    vote(x["name"].rsplit("-", 1)[0], "COIN" if x.get("category") == "Crypto" else x.get("subCategory"))
        except (KeyError, TypeError, AttributeError):
            continue
    return {c: max(set(v), key=lambda k: (v.count(k), k != "crypto")) for c, v in votes.items()} | _FIXED


CHAIN_OF = {"Hyperliquid": "Hyperliquid L1", "Hyperliquid trade.xyz": "Hyperliquid L1", "Hyperliquid entropy.io": "Hyperliquid L1", "Hyperliquid paragon": "Hyperliquid L1", "dYdX": "dYdX Chain", "Lighter": "Lighter (Ethereum layer 2)", "Aster": "Aster's own network", "Paradex": "Paradex (Starknet)",
            "Extended": "Starknet", "Pacifica": "Pacifica (Solana deposits)", "Orderly": "Orderly (many chains)", "GMX": "Arbitrum"}

# ---------------------------------------------------------------- daily volume history, in dollars
_d = lambda ms: int(float(ms) // 86400000)
CANDLES = {
    **{v: (lambda s, a, b: (HL, {"type": "candleSnapshot", "req": {"coin": s, "interval": "1d", "startTime": a, "endTime": b}}), lambda d: [(_d(x["t"]), float(x["v"]) * float(x["c"])) for x in d]) for v in ("Hyperliquid", "Hyperliquid trade.xyz", "Hyperliquid entropy.io", "Hyperliquid paragon")},
    "Lighter": (lambda s, a, b: f"https://mainnet.zklighter.elliot.ai/api/v1/candles?market_id={s}&resolution=1d&start_timestamp={a}&end_timestamp={b}&count_back=100", lambda d: [(_d(x["t"]), float(x["V"])) for x in d["c"]]),
    "Aster": (lambda s, a, b: f"https://fapi.asterdex.com/fapi/v1/klines?symbol={s}USDT&interval=1d&startTime={a}&limit=100", lambda d: [(_d(x[0]), float(x[7])) for x in d]),
    "Extended": (lambda s, a, b: f"https://api.starknet.extended.exchange/api/v1/info/candles/{s}-USD/trades?interval=P1D&limit=100", lambda d: [(_d(x["T"]), float(x["v"]) * float(x["c"])) for x in d["data"]]),
    "Pacifica": (lambda s, a, b: f"https://api.pacifica.fi/api/v1/kline?symbol={s}&interval=1d&start_time={a}", lambda d: [(_d(x["t"]), float(x["v"]) * float(x["c"])) for x in d["data"]]),
    "dYdX": (lambda s, a, b: f"https://indexer.dydx.trade/v4/candles/perpetualMarkets/{s}-USD?resolution=1DAY&limit=100", lambda d: [(_day(x["startedAt"]), float(x["usdVolume"])) for x in d["candles"]]),
    "Backpack": (lambda s, a, b: f"https://api.backpack.exchange/api/v1/klines?symbol={s}_USDC_PERP&interval=1d&startTime={a // 1000}", lambda d: [(_day(x["start"]), float(x["quoteVolume"])) for x in d]),
    "Binance": (lambda s, a, b: f"https://fapi.binance.com/fapi/v1/klines?symbol={s}USDT&interval=1d&startTime={a}&limit=100", lambda d: [(_d(x[0]), float(x[7])) for x in d]),
    "Bybit": (lambda s, a, b: f"https://api.bybit.com/v5/market/kline?category=linear&symbol={s}USDT&interval=D&limit=100", lambda d: [(_d(x[0]), float(x[6])) for x in d["result"]["list"]]),
    "OKX": (lambda s, a, b: f"https://www.okx.com/api/v5/market/history-candles?instId={s}-USDT-SWAP&bar=1Dutc&limit=100", lambda d: [(_d(x[0]), float(x[7])) for x in d["data"]]),
    "Bitget": (lambda s, a, b: f"https://api.bitget.com/api/v2/mix/market/candles?symbol={s}USDT&productType=USDT-FUTURES&granularity=1D&limit=90", lambda d: [(_d(x[0]), float(x[6])) for x in d["data"]]),
    "Gate": (lambda s, a, b: f"https://api.gateio.ws/api/v4/futures/usdt/candlesticks?contract={s}_USDT&interval=1d&limit=100", lambda d: [(_d(x["t"] * 1000), float(x["sum"])) for x in d]),
    "KuCoin": (lambda s, a, b: f"https://api-futures.kucoin.com/api/v1/kline/query?symbol={s}USDTM&granularity=1440&from={a}&to={b}", lambda d: [(_d(x[0]), float(x[6])) for x in d["data"]]),
    "Kraken Futures": (lambda s, a, b: f"https://futures.kraken.com/api/charts/v1/trade/PF_{s}USD/1d?from={a // 1000}", lambda d: [(_d(x["time"]), float(x["volume"]) * float(x["close"])) for x in d["candles"]]),
}


def _day(iso):
    import calendar
    return calendar.timegm(time.strptime(iso[:10], "%Y-%m-%d")) // 86400


# On-chain venues whose markets I can't list one by one: total open positions only, from DefiLlama
OTHERS = {"Ostium": "Arbitrum", "Variational": "Arbitrum", "Gains Network": "Arbitrum, Base, Polygon", "Avantis": "Base", "edgeX V2": "edgeX L1", "Grvt Perps": "GRVT", "Ondo Perps": "off-chain matching", "QFEX": "off-chain matching"}

# ---------------------------------------------------------------- everything else, whole lists
LLAMA = {
    "yields": "https://yields.llama.fi/pools", "borrow": "https://yields.llama.fi/lendBorrow", "chains": "https://api.llama.fi/v2/chains", "stables": "https://stablecoins.llama.fi/stablecoins?includePrices=true",
    "dexs": "https://api.llama.fi/overview/dexs?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true", "hacks": "https://api.llama.fi/hacks",
    "oi": "https://api.llama.fi/overview/open-interest?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true",
}
OTHER = {
    "growthepie": "https://api.growthepie.com/v1/fundamentals.json",
    "fear_greed": "https://api.alternative.me/fng/?limit=31",
    "onchain": "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc,eth&metrics=CapMVRVCur,AdrActCnt,FlowInExUSD,FlowOutExUSD,SplyExNtv,PriceUSD&frequency=1d&page_size=80&start_time={start}",
    "dvol_btc": "https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&resolution=3600&start_timestamp={h0}&end_timestamp={h1}",
    "dvol_eth": "https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=ETH&resolution=3600&start_timestamp={h0}&end_timestamp={h1}",
    "options_btc": "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option",
    "options_eth": "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=ETH&kind=option",
    "sofr": "https://markets.newyorkfed.org/api/rates/secured/sofr/last/1.json",
    "fx": "https://api.frankfurter.dev/v1/latest?base=USD",
    "vix": "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
    "global": "https://api.coingecko.com/api/v3/global",
    "caps": "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&per_page=250&page=1",
    "solana_pools": "https://api.dexscreener.com/token-pairs/v1/solana/So11111111111111111111111111111111111111112",
    "solana_prices": "https://lite-api.jup.ag/price/v3?ids=So11111111111111111111111111111111111111112,cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij,7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs,JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN,Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh,XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W,XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB",
    "solana_health": ("https://api.mainnet-beta.solana.com", {"jsonrpc": "2.0", "id": 1, "method": "getRecentPerformanceSamples", "params": [3]}),
    "l2beat": "https://api.ethbeat.org/v1/project/{slug}",
    "qms_stats": "https://testnet.qmsscan.io/api/v2/stats",
}
SOL_MINTS = {"So11111111111111111111111111111111111111112": "SOL", "cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij": "BTC", "7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs": "ETH", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": "JUP",
             "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh": "NVDA", "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W": "SPY", "XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB": "TSLA"}
L2 = {"Base": "base", "Arbitrum": "arbitrum", "Optimism": "optimism", "Unichain": "unichain", "Ink": "ink", "Linea": "linea", "World Chain": "worldchain", "Mantle": "mantle"}
WALLETS = {"KuCoin spot": "https://api.kucoin.com/api/v3/currencies", "Gate spot": "https://api.gateio.ws/api/v4/spot/currencies", "Bitget spot": "https://api.bitget.com/api/v2/spot/public/coins",
           "Coinbase spot": "https://api.exchange.coinbase.com/currencies", "Kraken spot": "https://api.kraken.com/0/public/Assets"}


def wallets(venue, d):
    """-> {coin: (deposits open, withdrawals open, cheapest withdrawal fee in coins or None)}. Only 5 exchanges publish this without a key."""
    yes = lambda x: str(x).lower() == "true"
    out = {}
    if venue == "KuCoin spot":
        for x in d["data"]:
            c = x.get("chains") or []
            out[x["currency"]] = (any(z["isDepositEnabled"] for z in c), any(z["isWithdrawEnabled"] for z in c), min((num(z["withdrawalMinFee"], 9e9) for z in c if z["isWithdrawEnabled"]), default=None))
    elif venue == "Bitget spot":
        for x in d["data"]:
            c = x.get("chains") or []
            out[x["coin"]] = (any(yes(z["rechargeable"]) for z in c), any(yes(z["withdrawable"]) for z in c), min((num(z["withdrawFee"], 9e9) for z in c if yes(z["withdrawable"])), default=None))
    elif venue == "Gate spot":
        for x in d:
            c = x.get("chains") or [x]
            out[x["currency"]] = (any(not z.get("deposit_disabled") for z in c), any(not z.get("withdraw_disabled") for z in c), None)
    elif venue == "Coinbase spot":
        for x in d:
            ok = x.get("status") == "online"
            out[x["id"]] = (ok, ok, None)
    else:
        for x in d["result"].values():
            s = x.get("status")
            out[x["altname"]] = (s in ("enabled", "deposit_only"), s in ("enabled", "withdrawal_only"), None)
    r = {}
    for k, v in out.items():
        c, m = coin(k)
        if c and m == 1:
            r[c] = v
    return r


ACROSS = "https://app.across.to/api/suggested-fees?inputToken={a}&outputToken={b}&originChainId={x}&destinationChainId={y}&amount=10000000000"
LENDERS = {"aave-v3", "aave-v4", "compound-v3", "fluid-lending", "morpho-blue", "sparklend", "spark-savings", "sky-lending", "euler-v2", "venus-core-pool", "moonwell-lending", "kamino-lend", "jupiter-lend", "hyperliquid-hlp", "lighter-llp", "maple", "tydro"}

BASKET = "BTC ETH SOL XRP BNB DOGE ADA TRX AVAX LINK SUI HYPE LTC BCH DOT UNI AAVE NEAR ARB OP PEPE ENA ONDO TAO ZEC HBAR CRV PENDLE LDO WLD".split()
# well-known stocks and funds listed on most venues, so depth can be compared like for like
STOCK_SET = "NVDA TSLA GOOGL AAPL META MSFT AMD INTC MU SNDK MSTR COIN HOOD PLTR CRCL SP500 DRAM SOXL".split()
STOCKS = ["TSLA", "NVDA", "SP500", "GOLD", "SILVER", "PAXG", "XAUT", "USDC"]


KYBER = {"Ethereum": "ethereum", "Base": "base", "Arbitrum": "arbitrum", "Optimism": "optimism", "BNB Chain": "bsc", "Polygon": "polygon", "Unichain": "unichain", "HyperEVM": "hyperevm", "Avalanche": "avalanche", "Monad": "monad", "Linea": "linea", "Sonic": "sonic", "Berachain": "berachain", "Mantle": "mantle"}
PARA = {"Ethereum", "Base", "Arbitrum", "Optimism", "BNB Chain", "Polygon", "Unichain", "Avalanche"}


def hosts():
    """Every host this tool may ever talk to (plus the chain connections in the registry)."""
    from urllib.parse import urlsplit
    us = []
    for a in (*SPOT.values(), *PERP.values()):
        us += [u() if callable(u) else u for u in a[0]]
    us.append(ORDERLY)
    for f, _ in BOOKS.values():
        x = f("X")
        us += x if isinstance(x, list) else [x]
    us += [CLOCK, *KIND_FEEDS.values(), *WALLETS.values(), OKX_SIZES, ACROSS, *LLAMA.values(), *OTHER.values(), "https://rpc.testnet.qms.finance", "https://iris-api.circle.com",
          "https://aggregator-api.kyberswap.com", "https://api.paraswap.io"]
    return {urlsplit(u[0] if isinstance(u, tuple) else u).hostname for u in us}
