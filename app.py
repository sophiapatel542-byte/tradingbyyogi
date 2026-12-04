"""
Trading King Scanner (local app) - PDF cha sector heatmap + relative weakness method.
Run:  pip install flask requests
      python trading_king_scanner.py
Open: http://localhost:5000
Educational tool only. Not SEBI-registered advice. NSE endpoints are unofficial.
"""
import os, time, urllib.parse as up
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request, Response
import requests
from concurrent.futures import ThreadPoolExecutor

app = Flask(__name__)
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/"}
S = requests.Session(); S.headers.update(H); _t = [0]; _cache = {}
POS = "profit surge jump gain rally upgrade buy order win record beat strong growth bullish rise target dividend".split()
NEG = "loss fall drop slump downgrade sell probe fraud miss cut weak penalty plunge crash decline bearish debt raid".split()


def warm():
    S.cookies.clear(); S.get("https://www.nseindia.com", timeout=10); _t[0] = time.time()


def nse(path, **params):
    if time.time() - _t[0] > 240: warm()
    for _ in range(2):
        r = S.get("https://www.nseindia.com/api/" + path, params=params, timeout=10)
        if r.status_code == 200:
            try: return r.json()
            except ValueError: pass
        warm()
    raise RuntimeError(f"NSE ne data nakarla ({path}, status {r.status_code}). Thoda velane retry kar.")


def tick(x): return round(x * 20) / 20


def news(name):
    try:
        url = "https://news.google.com/rss/search?q=" + up.quote(f"{name} site:moneycontrol.com when:3d") + "&hl=en-IN&gl=IN&ceid=IN:en"
        root = ET.fromstring(requests.get(url, headers=H, timeout=8).content)
        items = [{"title": i.findtext("title"), "link": i.findtext("link"), "date": i.findtext("pubDate")} for i in root.iter("item")][:4]
    except Exception:
        return [], 0
    sc = 0
    for it in items:
        w = it["title"].lower()
        sc += sum(k in w for k in POS) - sum(k in w for k in NEG)
    return items, sc


def analyse(s, sec_name, sec_pc, short, capital, risk_pct):
    sym, ltp = s["symbol"], s["lastPrice"]
    q = nse("quote-equity", symbol=sym)
    vwap = q["priceInfo"].get("vwap") or ltp
    name = q.get("info", {}).get("companyName", sym)
    orh = orl = None; orb_ready = False
    try:
        j = nse("chart-databyindex", index=sym + "EQN")
        g = j.get("grapthData") or j.get("graphData") or []
        if g:
            t0 = g[0][0]
            pts = [p[1] for p in g if p[0] <= t0 + 15 * 60000]
            orh, orl = max(pts), min(pts); orb_ready = g[-1][0] - t0 > 15 * 60000
    except Exception:
        pass
    A = ltp < vwap if short else ltp > vwap
    B = bool(orb_ready and (ltp < orl if short else ltp > orh))
    C = (sec_pc < -0.3) if short else (sec_pc > 0.3)
    if short:
        sl = min(max(vwap, ltp * 1.004) * 1.0005, ltp * 1.012)
    else:
        sl = max(min(vwap, ltp * 0.996) * 0.9995, ltp * 0.988)
    risk = abs(sl - ltp); d = -1 if short else 1
    tg = [tick(ltp + d * risk * m) for m in (1.5, 2, 3)]
    qty = int(capital * risk_pct / 100 / risk) if risk else 0
    items, ns = news(name)
    aligned = ns * (-1 if short else 1)
    passed = A + B + C
    if passed == 3 and aligned >= -1: v = "SHORT NOW" if short else "BUY NOW"
    elif passed >= 2 and aligned >= -2: v = "WAIT FOR TRIGGER"
    else: v = "AVOID"
    if passed == 3 and aligned <= -2: v = "WAIT FOR TRIGGER"
    return dict(symbol=sym, name=name, sector=sec_name, side="SHORT" if short else "BUY", ltp=ltp, pchange=s["pChange"],
                volume=s.get("totalTradedVolume"), vwap=round(vwap, 2), orh=orh, orl=orl, orb_ready=orb_ready,
                A=A, B=B, C=C, entry=tick(ltp), sl=tick(sl), targets=tg, qty=qty, risk_per_share=round(risk, 2),
                news=items, news_score=ns, verdict=v)


def scan(capital, risk_pct):
    ai = nse("allIndices")["data"]
    idx = {d["index"]: d for d in ai}
    sec = sorted([d for d in ai if d.get("key") == "SECTORAL INDICES"], key=lambda d: d["percentChange"])
    nf, nb = idx["NIFTY 50"]["percentChange"], idx.get("NIFTY BANK", {}).get("percentChange", 0)
    gr = sum(d["percentChange"] > 0 for d in sec) / (len(sec) or 1)
    bias = "BEARISH" if (nf <= -0.2 and gr <= 0.4) else "BULLISH" if (nf >= 0.2 and gr >= 0.6) else "NEUTRAL"
    now = datetime.now(timezone(timedelta(hours=5.5)))
    mins = now.hour * 60 + now.minute
    out = dict(bias=bias, nifty=nf, banknifty=nb, green_ratio=round(gr, 2), time=now.strftime("%d %b %H:%M IST"),
               market_open=now.weekday() < 5 and 555 <= mins <= 930,
               sectors=[dict(name=d["index"], pc=d["percentChange"]) for d in sec], trades=[])
    if bias == "NEUTRAL": return out
    short = bias == "BEARISH"
    order = sec if short else sec[::-1]
    jobs = []
    for sd, n in ((order[0], 3), (order[1], 2)):
        try:
            rows = [r for r in nse("equity-stockIndices", index=sd["index"])["data"] if not r.get("priority")]
        except Exception:
            continue
        rows = [r for r in rows if (r["pChange"] <= -0.5 if short else r["pChange"] >= 0.5)]
        rows.sort(key=lambda r: r["pChange"], reverse=not short)
        jobs += [(r, sd) for r in rows[:n]]

    def run(j):
        r, sd = j
        try: return analyse(r, sd["index"], sd["percentChange"], short, capital, risk_pct)
        except Exception as ex: out.setdefault("warnings", []).append(f"{r['symbol']}: {ex}")

    with ThreadPoolExecutor(5) as ex:
        out["trades"] = [t for t in ex.map(run, jobs) if t]
    return out


@app.route("/api/scan")
def api():
    cap = float(request.args.get("capital", 100000)); rk = float(request.args.get("risk", 1))
    key = (cap, rk)
    if key in _cache and time.time() - _cache[key][0] < 20: return jsonify(_cache[key][1])
    try: d = scan(cap, rk)
    except Exception as e: return jsonify(error=str(e))
    _cache[key] = (time.time(), d)
    return jsonify(d)


@app.route("/")
def home(): return Response(PAGE, mimetype="text/html")


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Trading King Scanner</title><style>
:root{--bg:#f6f7f9;--card:#fff;--tx:#111827;--mu:#6b7280;--bd:#e5e7eb;--g:#16a34a;--r:#dc2626;--y:#d97706}
@media(prefers-color-scheme:dark){:root{--bg:#0f1420;--card:#171e2e;--tx:#e5e7eb;--mu:#9ca3af;--bd:#273046}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px system-ui,sans-serif;padding:16px;max-width:1000px;margin:auto}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;margin:12px 0}
h1{font-size:20px}h2{font-size:16px;margin:0 0 8px}.mu{color:var(--mu);font-size:13px}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
input{width:110px;padding:6px;border:1px solid var(--bd);border-radius:8px;background:var(--card);color:var(--tx)}
button{padding:7px 14px;border:0;border-radius:8px;background:#2563eb;color:#fff;cursor:pointer}
.g{color:var(--g)}.r{color:var(--r)}.pill{padding:3px 10px;border-radius:99px;font-weight:700;color:#fff}
.bar{display:flex;align-items:center;gap:8px;font-size:13px;margin:3px 0}.bar i{display:block;height:8px;border-radius:4px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px;margin:10px 0}.grid div{border:1px solid var(--bd);border-radius:8px;padding:8px}
.grid b{display:block;font-size:16px}a{color:#2563eb}</style></head><body>
<h1>Trading King Scanner <span class="mu">· live NSE + Moneycontrol news</span></h1>
<div class="card row">Capital ₹ <input id="cap" type="number" value="100000"> Risk % <input id="rk" type="number" step="0.1" value="1">
<button onclick="load()">Refresh</button><span id="st" class="mu"></span></div>
<div id="out"></div>
<p class="mu">⚠ Educational tool, SEBI-registered advice nahi. Signals rule-based ahet, profit cha guarantee nahi. Max 2 trades/day, risk 1–1.5%. Pahile paper-trade kara.</p>
<script>
const $=s=>document.querySelector(s),cl=v=>v>=0?'g':'r',col=v=>/BUY|SHORT/.test(v)?'var(--g)':v.startsWith('WAIT')?'var(--y)':'var(--r)';
const ck=(b,t)=>`<span class="${b?'g':'r'}">${b?'✔':'✘'} ${t}</span>`;
async function load(){
 $('#st').textContent='Loading…';
 try{const d=await(await fetch(`/api/scan?capital=${$('#cap').value}&risk=${$('#rk').value}`)).json();
  if(d.error){$('#st').textContent='Error: '+d.error;return}
  $('#st').textContent=(d.market_open?'🟢 Market open':'🔴 Market closed (last session data)')+' · '+d.time;render(d)}
 catch(e){$('#st').textContent='Error: '+e}}
function render(d){
 const bc=d.bias=='BULLISH'?'var(--g)':d.bias=='BEARISH'?'var(--r)':'var(--y)';
 let h=`<div class="card"><h2>Market bias: <span class="pill" style="background:${bc}">${d.bias}</span></h2>
 Nifty 50 <b class="${cl(d.nifty)}">${d.nifty}%</b> · Bank Nifty <b class="${cl(d.banknifty)}">${d.banknifty}%</b> · Green sectors ${Math.round(d.green_ratio*100)}%
 ${d.bias=='NEUTRAL'?'<p><b>NO TRADE</b> – market direction clear nahi. Capital preservation pahile.</p>':''}</div>`;
 const mx=Math.max(...d.sectors.map(s=>Math.abs(s.pc)),.1);
 h+='<div class="card"><h2>Sector heatmap</h2>'+d.sectors.map(s=>`<div class="bar"><span style="width:200px">${s.name}</span><i style="width:${Math.abs(s.pc)/mx*150}px;background:var(--${s.pc>=0?'g':'r'})"></i><span class="${cl(s.pc)}">${s.pc}%</span></div>`).join('')+'</div>';
 d.trades.forEach(t=>{h+=`<div class="card"><div class="row"><h2 style="margin:0">${t.symbol}</h2><span class="mu">${t.sector}</span>
 <span class="pill" style="background:${col(t.verdict)}">${t.verdict}</span></div>
 <p>LTP ₹${t.ltp} <b class="${cl(t.pchange)}">${t.pchange}%</b> · VWAP ₹${t.vwap} · OR High/Low ${t.orh??'-'} / ${t.orl??'-'}${t.orb_ready?'':' (ORB 9:30 nantar)'}</p>
 <div class="row">${ck(t.A,'VWAP side')} ${ck(t.B,'ORB breakout')} ${ck(t.C,'Sector sync')} <span>News score: <b class="${cl(t.news_score*(t.side=='BUY'?1:-1))}">${t.news_score}</b></span></div>
 ${t.verdict=='AVOID'?'':`<div class="grid"><div>Entry<b>₹${t.entry}</b></div><div>Stop Loss<b class="r">₹${t.sl}</b></div>
 <div>T1 (1:1.5)<b class="g">₹${t.targets[0]}</b></div><div>T2 (1:2)<b class="g">₹${t.targets[1]}</b></div><div>T3 (1:3)<b class="g">₹${t.targets[2]}</b></div>
 <div>Qty<b>${t.qty}</b><span class="mu">risk/sh ₹${t.risk_per_share}</span></div></div>
 <p class="mu">T1 var 50% book kara ani SL entry var ana.</p>`}
 <b>Moneycontrol news</b><ul>${t.news.map(n=>`<li><a href="${n.link}" target="_blank" rel="noopener">${n.title}</a></li>`).join('')||'<li class="mu">Garje chya news nahit</li>'}</ul></div>`});
 if(d.warnings)h+=`<p class="mu">${d.warnings.join('<br>')}</p>`;
 $('#out').innerHTML=h}
load();setInterval(load,30000);
</script></body></html>"""

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port=port)
