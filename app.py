
import os
import math
import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="SMC PRO Signals")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"]
)

TWELVE_KEY = os.getenv("TWELVEDATA_API_KEY", "")
FRAMES = {
    "M1": ("1min", "1m"),
    "M5": ("5min", "5m"),
    "M15": ("15min", "15m"),
    "M30": ("30min", "30m"),
    "H1": ("1h", "1h"),
    "H4": ("4h", "4h"),
    "D1": ("1day", "1d"),
    "W1": ("1week", "1w")
}

def get_candles(symbol, tf):
    if symbol == "BTCUSD":
        interval = FRAMES[tf][1]
        url = "https://data-api.binance.vision/api/v3/klines"
        r = requests.get(url, params={
            "symbol": "BTCUSDT", "interval": interval, "limit": 250
        }, timeout=15)
        r.raise_for_status()
        rows = r.json()
        return [{
            "o": float(x[1]), "h": float(x[2]),
            "l": float(x[3]), "c": float(x[4])
        } for x in rows]

    if not TWELVE_KEY:
        raise ValueError("Gold data needs a Twelve Data API key.")
    interval = FRAMES[tf][0]
    url = "https://api.twelvedata.com/time_series"
    r = requests.get(url, params={
        "symbol": "XAU/USD", "interval": interval,
        "outputsize": 250, "apikey": TWELVE_KEY
    }, timeout=20)
    r.raise_for_status()
    data = r.json()
    if "values" not in data:
        raise ValueError(data.get("message", "Gold data unavailable"))
    return [{
        "o": float(x["open"]), "h": float(x["high"]),
        "l": float(x["low"]), "c": float(x["close"])
    } for x in reversed(data["values"])]

def ema(values, period):
    if len(values) < period:
        return sum(values) / len(values)
    alpha = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result
    return result

def analyse(candles):
    if len(candles) < 60:
        raise ValueError("Not enough candle history.")
    closes = [x["c"] for x in candles]
    highs = [x["h"] for x in candles]
    lows = [x["l"] for x in candles]
    last = candles[-1]
    price = last["c"]

    e20, e50, e200 = ema(closes, 20), ema(closes, 50), ema(closes, 200)
    recent_high = max(highs[-21:-1])
    recent_low = min(lows[-21:-1])
    prior_high = max(highs[-31:-6])
    prior_low = min(lows[-31:-6])

    tr = []
    for i in range(1, len(candles)):
        tr.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i-1]),
            abs(lows[i] - closes[i-1])
        ))
    atr = sum(tr[-14:]) / 14
    if atr <= 0:
        raise ValueError("Unable to calculate volatility.")

    bull_bos = price > prior_high
    bear_bos = price < prior_low
    bull_sweep = lows[-1] < min(lows[-10:-1]) and price > lows[-1] + (highs[-1]-lows[-1])*0.6
    bear_sweep = highs[-1] > max(highs[-10:-1]) and price < lows[-1] + (highs[-1]-lows[-1])*0.4
    bullish_trend = e20 > e50 and e50 > e200
    bearish_trend = e20 < e50 and e50 < e200
    body = abs(last["c"] - last["o"])
    displacement = body > atr * 0.7
    bullish_candle = last["c"] > last["o"]
    bearish_candle = last["c"] < last["o"]

    buy = 0
    sell = 0
    buy += 25 if bullish_trend else 0
    sell += 25 if bearish_trend else 0
    buy += 20 if bull_bos else 0
    sell += 20 if bear_bos else 0
    buy += 20 if bull_sweep else 0
    sell += 20 if bear_sweep else 0
    buy += 15 if displacement and bullish_candle else 0
    sell += 15 if displacement and bearish_candle else 0
    buy += 10 if price > e20 else 0
    sell += 10 if price < e20 else 0
    buy += 10 if bullish_candle else 0
    sell += 10 if bearish_candle else 0

    direction = "WAIT"
    score = max(buy, sell)
    if buy >= 65 and buy > sell:
        direction = "BUY"
    elif sell >= 65 and sell > buy:
        direction = "SELL"

    if direction == "BUY":
        entry = price
        sl = min(recent_low, price - atr * 1.2)
        risk = entry - sl
        tp = entry + 3 * risk
    elif direction == "SELL":
        entry = price
        sl = max(recent_high, price + atr * 1.2)
        risk = sl - entry
        tp = entry - 3 * risk
    else:
        entry = sl = tp = None

    return {
        "signal": direction,
        "score": score,
        "price": price,
        "entry": entry,
        "stop_loss": sl,
        "take_profit": tp,
        "risk_reward": "1:3",
        "trend": "BULLISH" if bullish_trend else "BEARISH" if bearish_trend else "MIXED",
        "bos": "Bullish BOS" if bull_bos else "Bearish BOS" if bear_bos else "No confirmed BOS",
        "liquidity": "Bullish sweep" if bull_sweep else "Bearish sweep" if bear_sweep else "No sweep",
        "atr": atr,
        "supply_zone": [recent_high, recent_high + atr * 0.25],
        "demand_zone": [recent_low - atr * 0.25, recent_low],
        "note": "Educational heuristic only; confirm before trading."
    }

@app.get("/api/signal")
def signal(symbol: str = "BTCUSD", timeframe: str = "M15"):
    symbol = symbol.upper()
    timeframe = timeframe.upper()
    if symbol not in ("BTCUSD", "XAUUSD") or timeframe not in FRAMES:
        return JSONResponse({"error": "Unsupported symbol or timeframe."}, status_code=400)
    try:
        candles = get_candles(symbol, timeframe)
        result = analyse(candles)
        result.update({"symbol": symbol, "timeframe": timeframe})
        return result
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)

@app.get("/", response_class=HTMLResponse)
def home():
    return """
<!doctype html>
<html>
<head>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#101827">
<title>SMC PRO Signals</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101827;color:#f4f7fb;font-family:Arial,sans-serif;padding:18px}
header{font-size:25px;font-weight:bold;margin:8px 0 5px}.sub{color:#a9b6c9;margin-bottom:20px}
.panel{background:#1b293c;border:1px solid #34445b;border-radius:15px;padding:17px;margin:12px 0}
select,button{background:#263951;color:white;border:1px solid #52647b;border-radius:9px;padding:12px;font-size:16px}
button{background:#087dba;border:0;font-weight:bold;width:100%;margin-top:12px}
select{width:48%}.signal{font-size:30px;font-weight:bold;margin:12px 0}
.green{color:#3ce0a0}.red{color:#ff7777}.yellow{color:#ffd36b}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.metric{background:#263951;padding:12px;border-radius:10px;overflow-wrap:anywhere}
.small{font-size:12px;color:#a9b6c9}.value{font-size:17px;margin-top:6px}
</style>
</head>
<body>
<header>⚡ SMC PRO SIGNALS</header>
<div class="sub">BTCUSD • XAUUSD | Signals only — no auto trading</div>
<div class="panel">
<select id="symbol"><option>BTCUSD</option><option>XAUUSD</option></select>
<select id="tf">
<option>M1</option><option>M5</option><option selected>M15</option>
<option>M30</option><option>H1</option><option>H4</option>
<option>D1</option><option>W1</option>
</select>
<button onclick="loadSignal()">CHECK SIGNAL</button>
</div>
<div class="panel">
<div class="small">CURRENT SIGNAL</div>
<div id="signal" class="signal yellow">WAITING</div>
<div id="description">Choose a market and timeframe.</div>
</div>
<div class="panel grid">
<div class="metric"><div class="small">CONFLUENCE SCORE</div><div id="score" class="value">—</div></div>
<div class="metric"><div class="small">MARKET TREND</div><div id="trend" class="value">—</div></div>
<div class="metric"><div class="small">ENTRY</div><div id="entry" class="value">—</div></div>
<div class="metric"><div class="small">STOP LOSS</div><div id="sl" class="value">—</div></div>
<div class="metric"><div class="small">TAKE PROFIT (3R)</div><div id="tp" class="value">—</div></div>
<div class="metric"><div class="small">RISK / REWARD</div><div class="value">1:3</div></div>
<div class="metric"><div class="small">STRUCTURE</div><div id="bos" class="value">—</div></div>
<div class="metric"><div class="small">LIQUIDITY</div><div id="liq" class="value">—</div></div>
</div>
<div class="panel">
<div class="small">SUPPLY ZONE</div><div id="supply" class="value">—</div>
<div class="small" style="margin-top:15px">DEMAND ZONE</div><div id="demand" class="value">—</div>
<div id="status" class="small" style="margin-top:15px">Signals refresh when you press the button.</div>
</div>
<script>
const el=id=>document.getElementById(id);
function fmt(x){return x==null?"—":Number(x).toFixed(2)}
async function loadSignal(){
 el("status").textContent="Loading market data...";
 try{
 const s=el("symbol").value,t=el("tf").value;
 const r=await fetch(`/api/signal?symbol=${s}&timeframe=${t}`);
 const d=await r.json();
 if(!r.ok)throw new Error(d.error||"Data unavailable");
 el("signal").textContent=d.signal;
 el("signal").className="signal "+(d.signal==="BUY"?"green":d.signal==="SELL"?"red":"yellow");
 el("description").textContent=d.symbol+" • "+d.timeframe+" • "+d.note;
 el("score").textContent=d.score+" / 100";
 el("trend").textContent=d.trend;
 el("entry").textContent=fmt(d.entry);
 el("sl").textContent=fmt(d.stop_loss);
 el("tp").textContent=fmt(d.take_profit);
 el("bos").textContent=d.bos;
 el("liq").textContent=d.liquidity;
 el("supply").textContent=d.supply_zone.map(fmt).join(" – ");
 el("demand").textContent=d.demand_zone.map(fmt).join(" – ");
 el("status").textContent="Updated: "+new Date().toLocaleTimeString();
 if(d.signal!=="WAIT" && "Notification" in window && Notification.permission==="granted"){
 new Notification("SMC PRO "+d.signal,{body:s+" "+t+" | Score "+d.score});
 }
 }catch(e){el("status").textContent="Error: "+e.message;}
}
if("Notification" in window && Notification.permission==="default"){
 Notification.requestPermission();
}
loadSignal();
</script>
</body>
</html>
"""
