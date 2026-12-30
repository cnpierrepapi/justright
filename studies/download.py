"""Download the price, funding and background history the studies are scored on, into research/hist. Public data, no keys.

python studies/download.py daily                          -> six years of daily prices, delisted coins included
python studies/download.py hourly                         -> two years of hourly prices for 30 big coins
python studies/download.py fund Binance,Bybit,dYdX,Aster  -> 330 days of funding
python studies/download.py fund Hyperliquid               -> 200 days of funding, slow because of its request limit
python studies/download.py ctx                            -> fear and greed, stablecoins, VIX, options and on-chain numbers"""
import json,urllib.request,urllib.error,time,sys,os,threading,concurrent.futures as cf,gzip,random,pathlib
H=str(pathlib.Path(__file__).parents[1]/"research/hist")
D=86400000; now=int(time.time()*1000)
C="BTC ETH SOL XRP BNB DOGE ADA TRX AVAX LINK SUI HYPE LTC BCH DOT UNI AAVE NEAR ARB OP PEPE ENA ONDO TAO ZEC HBAR CRV PENDLE LDO WLD".split()
locks={}; last={}
def g(u,b=None,rate=8,host=None):
    h=host or u.split("/")[2]; L=locks.setdefault(h,threading.Lock())
    for k in range(5):
        with L:
            w=last.get(h,0)+1/rate-time.time()
            if w>0: time.sleep(w)
            last[h]=time.time()
        try:
            r=urllib.request.Request(u,json.dumps(b).encode() if b else None,{"user-agent":"Mozilla/5.0","content-type":"application/json","accept-encoding":"gzip"})
            raw=urllib.request.urlopen(r,timeout=15).read(); return json.loads(gzip.decompress(raw) if raw[:2]==b"\x1f\x8b" else raw)
        except urllib.error.HTTPError as e:
            if e.code in(400,404): return None
            time.sleep(2*(k+1)+random.random())
        except Exception: time.sleep(1+k)
    return None
def daily():
    S=[(s["symbol"],s["status"]) for s in g("https://data-api.binance.vision/api/v3/exchangeInfo?permissions=SPOT")["symbols"] if s["quoteAsset"]=="USDT"]
    bad=("UPUSDT","DOWNUSDT","BULLUSDT","BEARUSDT"); S=[s for s in S if not s[0].endswith(bad)]
    def one(s):
        out=[]; t=now-6*365*D
        while True:
            k=g(f"https://data-api.binance.vision/api/v3/klines?symbol={s[0]}&interval=1d&startTime={t}&limit=1000",rate=22)
            if not k: break
            out+=[[x[0]//D,float(x[4]),float(x[7])] for x in k]
            if len(k)<1000: break
            t=k[-1][0]+D
        return s[0][:-4],s[1],out
    r={a:{"status":st,"k":k} for a,st,k in cf.ThreadPoolExecutor(12).map(one,S) if len(k)>60}
    json.dump(r,open(H+"/daily.json","w")); print("daily coins",len(r),"delisted",sum(v["status"]!="TRADING" for v in r.values()))
def hourly():
    def one(c):
        out=[]; t=now-730*D
        while True:
            k=g(f"https://data-api.binance.vision/api/v3/klines?symbol={c}USDT&interval=1h&startTime={t}&limit=1000",rate=22)
            if not k: break
            out+=[[x[0]//3600000,float(x[2]),float(x[3]),float(x[4]),float(x[7])] for x in k]
            if len(k)<1000: break
            t=k[-1][0]+3600000
        return c,out
    r=dict(cf.ThreadPoolExecutor(12).map(one,C)); json.dump(r,open(H+"/hourly.json","w")); print("hourly",{c:len(v) for c,v in r.items()})
def fund():
    a=now-(200 if "Hyperliquid" in sys.argv[2] else 330)*D
    def hl(c):
        o=[]; t=a
        while t<now:
            x=g("https://api.hyperliquid.xyz/info",{"type":"fundingHistory","coin":"kPEPE" if c=="PEPE" else c,"startTime":t},rate=0.42)
            if x is None: raise Exception("gap in history")
            if not x: break
            o+=[[y["time"]//3600000,float(y["fundingRate"])] for y in x]
            if len(x)<500: break
            t=x[-1]["time"]+1
        return o
    def bn(c,h="fapi.binance.com"):
        o=[]; t=a; s=("1000" if c=="PEPE" else "")+c+"USDT"
        while True:
            x=g(f"https://{h}/fapi/v1/fundingRate?symbol={s}&startTime={t}&limit=1000",rate=1.4 if "binance" in h else 4)
            if not x: break
            o+=[[y["fundingTime"]//3600000,float(y["fundingRate"])] for y in x]
            if len(x)<1000: break
            t=x[-1]["fundingTime"]+1
        return o
    def by(c):
        o=[]; e=now; s=("1000" if c=="PEPE" else "")+c+"USDT"
        while e>a:
            x=g(f"https://api.bybit.com/v5/market/funding/history?category=linear&symbol={s}&limit=200&endTime={e}",rate=8)
            x=x and x["result"]["list"]
            if not x: break
            o+=[[int(y["fundingRateTimestamp"])//3600000,float(y["fundingRate"])] for y in x]; e=int(x[-1]["fundingRateTimestamp"])-1
        return sorted(o)
    def dy(c):
        o=[]; iso=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(now/1000))
        for _ in range(9):
            x=g(f"https://indexer.dydx.trade/v4/historicalFunding/{c}-USD?limit=1000&effectiveBeforeOrAt={iso}",rate=6)
            x=x and x.get("historicalFunding")
            if not x: break
            for y in x:
                T=time.mktime(time.strptime(y["effectiveAt"][:19],"%Y-%m-%dT%H:%M:%S"))-time.timezone; o.append([int(T//3600),float(y["rate"])])
            if len(x)<1000: break
            iso=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(o[-1][0]*3600-1))
        return sorted(o)
    want=sys.argv[2].split(",")
    F={"Hyperliquid":hl,"Binance":bn,"Bybit":by,"dYdX":dy,"Aster":lambda c:bn(c,"fapi.asterdex.com")}
    F={k:v for k,v in F.items() if k in want}
    ex=cf.ThreadPoolExecutor(20); fs={(v,c):ex.submit(f,c) for v,f in F.items() for c in C}
    r={}
    for (v,c),f in fs.items():
        try: r.setdefault(v,{})[c]=f.result()
        except Exception as e: print(v,c,e)
    json.dump(r,open(H+"/fund_"+want[0]+".json","w")); print({v:(sum(len(x)>0 for x in d.values()),min(len(x) for x in d.values()),max(len(x) for x in d.values())) for v,d in r.items()})
def ctx():
    o={}
    x=g("https://api.alternative.me/fng/?limit=0"); o["feargreed"]={int(y["timestamp"])//86400:float(y["value"]) for y in x["data"]}
    x=g("https://stablecoins.llama.fi/stablecoincharts/all"); o["stables"]={int(y["date"])//86400:y["totalCirculatingUSD"].get("peggedUSD",0) for y in x}
    M={}
    for m in "PriceUSD,CapMVRVCur,AdrActCnt,FlowInExUSD,FlowOutExUSD,TxCnt,HashRate,FeeTotNtv,SplyExNtv".split(","):
        u=f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc,eth&metrics={m}&frequency=1d&page_size=10000&start_time=2019-01-01"
        n=0
        while u and n<4:
            x=g(u,rate=1.5); n+=1
            if not x: break
            for y in x["data"]:
                if y.get(m) is not None: M.setdefault(y["asset"]+":"+m,{})[int((time.mktime(time.strptime(y["time"][:10],"%Y-%m-%d"))-time.timezone)//86400)]=float(y[m])
            u=x.get("next_page_url")
    o.update(M)
    for c in("BTC","ETH"):
        d={}; e=now
        for _ in range(3):
            x=g(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={c}&resolution=1D&start_timestamp={e-1000*D}&end_timestamp={e}")
            if not x or not x["result"]["data"]: break
            d.update({y[0]//D:y[4] for y in x["result"]["data"]}); e=min(d)*D-1
        o["dvol:"+c]=d
    t=urllib.request.urlopen(urllib.request.Request("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",headers={"user-agent":"Mozilla/5.0"}),timeout=20).read().decode().splitlines()[1:]
    o["vix"]={int((time.mktime(time.strptime(l.split(",")[0],"%m/%d/%Y"))-time.timezone)//86400):float(l.split(",")[4]) for l in t if l[6:10]>="2019"}
    json.dump(o,open(H+"/ctx.json","w")); print({k:len(v) for k,v in o.items()})
if __name__=="__main__":
    jobs=dict(daily=daily,hourly=hourly,fund=fund,ctx=ctx)
    if len(sys.argv)<2 or sys.argv[1] not in jobs or (sys.argv[1]=="fund" and len(sys.argv)<3): sys.exit(__doc__)
    os.makedirs(H,exist_ok=True); t=time.time(); jobs[sys.argv[1]](); print(sys.argv[1],f"{time.time()-t:.0f}s",flush=True); os._exit(0)
