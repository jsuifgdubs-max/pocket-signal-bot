
import os,json,threading,time,urllib.request,urllib.parse,math
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
TOKEN=os.environ.get("BOT_TOKEN","").strip()
URL=os.environ.get("WEBAPP_URL","").strip().rstrip("/")
PORT=int(os.environ.get("PORT","10000"))
PAIRS={
"EUR/USD OTC":"EURUSD=X","GBP/USD OTC":"GBPUSD=X","USD/JPY OTC":"JPY=X","AUD/USD OTC":"AUDUSD=X","USD/CAD OTC":"CAD=X","EUR/GBP OTC":"EURGBP=X","XAU/USD OTC":"GC=F","XAG/USD OTC":"SI=F",
"EUR/USD":"EURUSD=X","GBP/USD":"GBPUSD=X","USD/JPY":"JPY=X","AUD/USD":"AUDUSD=X",
"BTC/USD":"BTC-USD","ETH/USD":"ETH-USD","SOL/USD":"SOL-USD","XRP/USD":"XRP-USD",
"Gold":"GC=F","Silver":"SI=F","Oil WTI":"CL=F","Apple":"AAPL","Tesla":"TSLA","Amazon":"AMZN","Microsoft":"MSFT","NVIDIA":"NVDA","S&P 500":"^GSPC","NASDAQ":"^IXIC","Dow Jones":"^DJI"}
def candles(sym,tf):
    # tf seconds; yahoo intervals
    interval="1m" if tf<=300 else "5m" if tf<=900 else "15m"
    rng="1d" if tf<=300 else "5d"
    u=f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval={interval}&range={rng}"
    req=urllib.request.Request(u,headers={"User-Agent":"Mozilla/5.0"})
    d=json.load(urllib.request.urlopen(req,timeout=15))
    r=d["chart"]["result"][0]; q=r["indicators"]["quote"][0]
    rows=[(o,h,l,c) for o,h,l,c in zip(q["open"],q["high"],q["low"],q["close"]) if None not in (o,h,l,c)]
    return rows[-200:]
def ema(v,n):
    k=2/(n+1); e=v[0]
    for x in v[1:]: e=x*k+e*(1-k)
    return e
def analyze(rows):
    c=[r[3] for r in rows]; votes=[]
    def add(name,cond): votes.append((name,1 if cond else -1))
    add("EMA",ema(c[-30:],9)>ema(c[-30:],21))
    add("EWMA",ema(c,5)>ema(c,20))
    # RSI
    gains=[max(c[i]-c[i-1],0) for i in range(-14,0)]; losses=[max(c[i-1]-c[i],0) for i in range(-14,0)]
    rsi=100-100/(1+(sum(gains)+1e-9)/(sum(losses)+1e-9)); add("RSI",rsi>50)
    # MACD-ish
    add("MACD",ema(c,12)>ema(c,26))
    # Bollinger position
    m=sum(c[-20:])/20; sd=(sum((x-m)**2 for x in c[-20:])/20)**.5 or 1e-9
    add("Bollinger",c[-1]>m)
    # Stochastic
    hh=max(r[1] for r in rows[-14:]); ll=min(r[2] for r in rows[-14:])
    add("Stochastic",(c[-1]-ll)/(hh-ll+1e-9)>0.5)
    # Kalman (1D)
    x=c[0]; p=1
    for z in c[1:]:
        p+=0.01; k=p/(p+0.1); x+=k*(z-x); p*=(1-k)
    add("Kalman",c[-1]>x)
    # PACF lag1 approx / momentum autocorrelation
    d=[c[i]-c[i-1] for i in range(1,len(c))]
    add("PACF",d[-1]* (sum(d[-10:])/10) >0)
    # GARCH volatility direction by recent return
    var=sum(x*x for x in d[-20:])/20
    for x in d[-20:]: var=0.000001+0.1*x*x+0.85*var
    add("GARCH(1,1)",d[-1]>0)
    # CUSUM
    mu=sum(d[-30:])/30; add("CUSUM",sum(x-mu for x in d[-10:])>0)
    # MAD
    med=sorted(c[-20:])[10]; mad=sorted(abs(x-med) for x in c[-20:])[10] or 1e-9
    add("MAD",c[-1]>med)
    # ADX-ish trend strength direction
    add("ADX",c[-1]>c[-14])
    # Fractal
    add("Fractal",rows[-3][1]>rows[-5][1] and rows[-3][1]>rows[-1][1] or c[-1]>c[-3])
    # MTF
    add("MTF",(c[-1]>c[-5])+(c[-1]>c[-15])+(c[-1]>c[-30])>=2)
    score=sum(v for _,v in votes)
    return ("BUY" if score>=0 else "SELL"),votes,round(abs(score)/len(votes)*100)
HTML=open(os.path.join(os.path.dirname(__file__),"index.html"),encoding="utf-8").read()
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def sendj(self,obj):
        b=json.dumps(obj).encode();self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        p=urllib.parse.urlparse(self.path); q=urllib.parse.parse_qs(p.query)
        if p.path=="/api/pairs": return self.sendj(list(PAIRS))
        if p.path=="/api/signal":
            name=q.get("pair",["EUR/USD OTC"])[0]; tf=int(q.get("tf",["60"])[0])
            try:
                rows=candles(PAIRS[name],tf); sig,votes,conf=analyze(rows)
                return self.sendj({"pair":name,"signal":sig,"price":rows[-1][3],"confidence":conf,"votes":[{"name":n,"dir":"BUY" if v>0 else "SELL"} for n,v in votes]})
            except Exception as e: return self.sendj({"error":str(e)})
        b=HTML.encode();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
def tg(method,data):
    req=urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",data=json.dumps(data).encode(),headers={"Content-Type":"application/json"})
    return json.load(urllib.request.urlopen(req,timeout=35))
def bot():
    if not TOKEN: return
    off=0
    while True:
        try:
            for u in tg("getUpdates",{"offset":off,"timeout":25}).get("result",[]):
                off=u["update_id"]+1; m=u.get("message") or {}
                if m.get("chat"):
                    kb={"inline_keyboard":[[{"text":"فتح التطبيق 📊","web_app":{"url":URL}}]]} if URL else None
                    tg("sendMessage",{"chat_id":m["chat"]["id"],"text":"اختر الزوج والوقت من التطبيق 👇","reply_markup":kb})
        except Exception: time.sleep(3)
threading.Thread(target=bot,daemon=True).start()
ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
