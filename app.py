"""
Trading King Scanner (local app) - PDF cha sector heatmap + relative weakness method.
Run:  pip install flask requests
      python trading_king_scanner.py
Open: http://localhost:5000
Educational tool only. Not SEBI-registered advice. NSE endpoints are unofficial.
"""
import os, csv, io, math, statistics, re, email.utils, random, time, urllib.parse as up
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


UAS = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
       "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
       "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
       "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"]


def warm():
    """Fresh cookies with a random browser identity (UA rotates on every retry)."""
    S.cookies.clear()
    S.headers.clear()
    S.headers.update({"User-Agent": random.choice(UAS), "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
                      "Accept-Encoding": "gzip, deflate", "Connection": "keep-alive", "Referer": "https://www.nseindia.com/market-data/live-equity-market",
                      "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin"})
    try:
        S.get("https://www.nseindia.com", headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}, timeout=10)
        S.get("https://www.nseindia.com/market-data/live-equity-market", timeout=10)
    except requests.RequestException:
        pass
    _t[0] = time.time()


def nse(path, **params):
    if time.time() < _down[0]: raise RuntimeError("NSE skipped (recently blocked)")
    if time.time() - _t[0] > 240: warm()
    r = None
    for _ in range(3):
        try:
            r = S.get("https://www.nseindia.com/api/" + path, params=params, timeout=12)
            if r.status_code == 200: _down[0] = 0; return r.json()
        except (requests.RequestException, ValueError):
            pass
        warm()
    _down[0] = time.time() + (60 if ist()[2] else 900)
    code = r.status_code if r is not None else "no response"
    raise RuntimeError(f"NSE ne data nakarla ({path}, status {code}). " + ("NSE ne ha server IP block kela asava, PC var chalva." if code in (401, 403) else "Thoda velane retry kar."))


def tick(x): return round(x * 20) / 20


def dom(u): return "Yahoo Finance" if "yahoo" in u else up.urlparse(u).netloc.replace("www.", "")


def news(name, sym=None):
    """Per-stock news: Google News (company name) + Yahoo Finance RSS (symbol), last 3 days, each headline tagged Positive/Negative/Neutral."""
    us = ["https://news.google.com/rss/search?q=" + up.quote(f'"{name}" stock when:3d') + "&hl=en-IN&gl=IN&ceid=IN:en"]
    if sym: us.append("https://feeds.finance.yahoo.com/rss/2.0/headline?s=" + up.quote(sym) + ".NS&region=IN&lang=en-IN")
    items, seen = [], set()
    for u in us:
        try:
            for i in ET.fromstring(requests.get(u, headers=H, timeout=8).content).iter("item"):
                t = clean(i.findtext("title"))
                try: ts = email.utils.parsedate_to_datetime(i.findtext("pubDate")).timestamp()
                except Exception: ts = 0
                if t and t not in seen and time.time() - 259200 <= ts <= time.time() + 3600:
                    seen.add(t); lb, sc = senti(t)
                    items.append(dict(title=t, link=safe(i.findtext("link")), ts=ts, sentiment=lb, score=sc, ago=ago(ts),
                                      src=clean(i.findtext("source")) or dom(u)))
        except Exception:
            pass
    items = sorted(items, key=lambda x: -x["ts"])[:5]
    return items, sum(x["score"] for x in items)


def hist(sym):
    try:
        t = datetime.now(timezone(timedelta(hours=5.5)))
        rows = nse("historical/cm/equity", symbol=sym, series='["EQ"]', **{"from": (t - timedelta(days=45)).strftime("%d-%m-%Y"), "to": t.strftime("%d-%m-%Y")})["data"]
        rows = [r for r in sorted(rows, key=lambda r: r["CH_TIMESTAMP"]) if r["CH_TIMESTAMP"] < t.strftime("%Y-%m-%d")]
        v = [r["CH_TOT_TRADED_QTY"] for r in rows[-20:]]
        l = rows[-1]; H, L, C = l["CH_TRADE_HIGH_PRICE"], l["CH_TRADE_LOW_PRICE"], l["CH_CLOSING_PRICE"]; p = (H + L + C) / 3
        return dict(cl=[r["CH_CLOSING_PRICE"] for r in rows[-21:]], avg=sum(v) / len(v), piv=dict(s2=tick(p - (H - L)), s1=tick(2 * p - H), p=tick(p), r1=tick(2 * p - L), r2=tick(p + (H - L))))
    except Exception:
        return hist_y(sym)


def options(sym, idx=False):
    """PCR, max pain, max OI support/resistance, OI change -> signal (+1 bullish, -1 bearish, 0 neutral)."""
    try:
        rc = nse("option-chain-indices" if idx else "option-chain-equities", symbol=sym)["records"]
        exp = rc["expiryDates"][0]; rows = [d for d in rc["data"] if d["expiryDate"] == exp]
        ce = {d["strikePrice"]: d["CE"] for d in rows if "CE" in d}; pe = {d["strikePrice"]: d["PE"] for d in rows if "PE" in d}
        coi, poi = sum(v["openInterest"] for v in ce.values()), sum(v["openInterest"] for v in pe.values())
        dc, dp = sum(v["changeinOpenInterest"] for v in ce.values()), sum(v["changeinOpenInterest"] for v in pe.values())
        ks = sorted(set(ce) | set(pe))
        mp = min(ks, key=lambda k: sum(ce[s]["openInterest"] * max(0, k - s) for s in ce) + sum(pe[s]["openInterest"] * max(0, s - k) for s in pe))
        pcr = round(poi / coi, 2) if coi else 0
        sig = 1 if (pcr >= 1.1 and dp > dc) else -1 if (pcr <= 0.9 and dc > dp) else 0
        return dict(pcr=pcr, maxpain=mp, support=max(pe, key=lambda k: pe[k]["openInterest"]), resistance=max(ce, key=lambda k: ce[k]["openInterest"]),
                    signal=sig, label={1: "Bullish (Put writing)", -1: "Bearish (Call writing)", 0: "Neutral"}[sig], expiry=exp, spot=rc.get("underlyingValue"), dte=(datetime.strptime(exp, "%d-%b-%Y").date() - datetime.now(timezone(timedelta(hours=5.5))).date()).days)
    except Exception:
        return None


FO_STATIC = ("RELIANCE TCS HDFCBANK ICICIBANK INFY SBIN BHARTIARTL ITC LT KOTAKBANK AXISBANK HINDUNILVR BAJFINANCE MARUTI SUNPHARMA TATAMOTORS TATASTEEL NTPC POWERGRID ONGC COALINDIA ASIANPAINT ULTRACEMCO TITAN "
             "WIPRO HCLTECH TECHM JSWSTEEL HINDALCO VEDL ADANIENT ADANIPORTS M&M BAJAJFINSV NESTLEIND DRREDDY CIPLA DIVISLAB EICHERMOT GRASIM HEROMOTOCO BPCL IOC GAIL SBILIFE HDFCLIFE INDUSINDBK TATACONSUM APOLLOHOSP "
             "BRITANNIA SHRIRAMFIN BEL HAL TRENT DLF PNB BANKBARODA CANBK FEDERALBNK IDFCFIRSTB YESBANK AUBANK RECLTD PFC IRCTC SAIL NMDC JINDALSTEL TATAPOWER PERSISTENT COFORGE MPHASIS LUPIN AUROPHARMA BIOCON TORNTPHARM "
             "ALKEM ZYDUSLIFE GODREJCP DABUR MARICO COLPAL PIDILITIND HAVELLS VOLTAS BHEL SIEMENS ABB CUMMINSIND POLYCAB DIXON INDIGO CHOLAFIN BAJAJ-AUTO TVSMOTOR ASHOKLEY BOSCHLTD MOTHERSON BALKRISHIND APOLLOTYRE "
             "PAYTM NYKAA POLICYBZR JIOFIN LICI DMART HINDPETRO PETRONET OIL IGL MGL UPL PIIND SRF DEEPAKNTR TATACHEM AMBUJACEM ACC SHREECEM DALBHARAT PAGEIND JUBLFOOD TATACOMM IDEA NAUKRI CONCOR LODHA OBEROIRLTY "
             "GODREJPROP MUTHOOTFIN MANAPPURAM LICHSGFIN BANDHANBNK RBLBANK SUNTV NATIONALUM HINDCOPPER ETERNAL ZOMATO").split()
_yc, _down = {}, [0]


def yfetch(ys):
    if ys in _yc and time.time() - _yc[ys][0] < 20: return _yc[ys][1]
    j = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + up.quote(ys) + "?interval=5m&range=1d", headers=H, timeout=8).json()["chart"]["result"][0]
    off, q = j["meta"].get("gmtoffset", 19800), j["indicators"]["quote"][0]
    r = ([dict(t=t, m=((t + off) % 86400) // 60, h=h, l=l, c=c, v=v or 0) for t, h, l, c, v in zip(j["timestamp"], q["high"], q["low"], q["close"], q["volume"]) if None not in (h, l, c)], j["meta"])
    _yc[ys] = (time.time(), r)
    return r


def ybars(ys): return yfetch(ys)[0]


def row_for(k, fo):
    """NSE row if we have it, else build the same fields from Yahoo (used when NSE blocks the server)."""
    r = fo.get(k)
    if r: return r
    if k not in fo: return None
    try:
        bars, m = yfetch(k + ".NS"); px = m["regularMarketPrice"]; prev = m.get("chartPreviousClose") or m.get("previousClose") or px
        return dict(symbol=k, lastPrice=round(px, 2), pChange=round((px - prev) / prev * 100, 2), totalTradedVolume=m.get("regularMarketVolume") or sum(b["v"] for b in bars))
    except Exception:
        return None


def hist_y(sym):
    try:
        j = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + up.quote(sym + ".NS") + "?interval=1d&range=3mo", headers=H, timeout=10).json()["chart"]["result"][0]
        q, off = j["indicators"]["quote"][0], j["meta"].get("gmtoffset", 19800); today = int((time.time() + off) // 86400)
        rows = [(h, l, c, v or 0) for t, h, l, c, v in zip(j["timestamp"], q["high"], q["low"], q["close"], q["volume"]) if None not in (h, l, c) and (t + off) // 86400 < today]
        H_, L_, C_, _ = rows[-1]; p = (H_ + L_ + C_) / 3
        return dict(cl=[r[2] for r in rows[-21:]], avg=sum(r[3] for r in rows[-20:]) / len(rows[-20:]), piv=dict(s2=tick(p - (H_ - L_)), s1=tick(2 * p - H_), p=tick(p), r1=tick(2 * p - L_), r2=tick(p + (H_ - L_))), closes=[r[2] for r in rows])
    except Exception:
        return None


def opt_model(sym, spot, t, sh, cap, rk, lot):
    """When the NSE option chain is not reachable: estimate ATM premium with Black-Scholes using the stock's 30-day realised volatility. Strike and expiry are approximate."""
    h = hist_y(sym) or {}; cl = h.get("closes") or []
    rets = [math.log(cl[i] / cl[i - 1]) for i in range(max(1, len(cl) - 30), len(cl))]
    iv = min(max(statistics.pstdev(rets) * math.sqrt(252) * 1.05, 0.15), 0.8) if len(rets) > 5 else 0.3
    step = 2.5 if spot < 100 else 5 if spot < 250 else 10 if spot < 1000 else 20 if spot < 2000 else 50 if spot < 5000 else 100
    K = round(spot / step) * step; ist_ = timezone(timedelta(hours=5.5)); nw = datetime.now(ist_)
    def lastTue(y, m):
        d = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=ist_) - timedelta(days=1)
        while d.weekday() != 1: d -= timedelta(days=1)
        return d.replace(hour=15, minute=30)
    ex = lastTue(nw.year, nw.month)
    if (ex.date() - nw.date()).days < 2: ex = lastTue(nw.year + (nw.month == 12), nw.month % 12 + 1)
    T = max((ex - nw).total_seconds(), 3600) / (365 * 86400); call = not sh; p0, dl = bs(spot, K, T, iv, call)
    lp = lambda x: round(max(0.05, bs(x, K, T * 0.995, iv, call)[0]), 2)
    ep, sp, tp = lp(t["entry"]), lp(t["sl"]), [lp(x) for x in t["targets"]]; lot = lot or lot_size(sym, ex.strftime("%d-%b-%Y")); ru = max(ep - sp, 0.05); lots = int(cap * rk / 100 / (lot * ru)) if lot else None
    return dict(type="CE" if call else "PE", strike=K, expiry=ex.strftime("%d-%b-%Y"), dte=(ex.date() - nw.date()).days, lot=lot, ltp=round(p0, 2), iv=round(iv * 100, 1), delta=round(dl, 2), entry=ep, sl=sp, targets=tp,
                gain=[round((x - ep) / ep * 100) for x in tp], loss=round((sp - ep) / ep * 100), lots=lots, allow=round(cap * rk / 100), cost=round(ep * lot * max(lots or 1, 1)) if lot else None,
                maxloss=round(ru * lot * (lots or 1)) if lot else None, spread=None, oi=None, vol=None, theta_warn=(ex.date() - nw.date()).days <= 3, chain=[], estimated=True)


def ist():
    n = datetime.now(timezone(timedelta(hours=5.5)))
    m = n.hour * 60 + n.minute
    return time.time(), m, n.weekday() < 5 and 555 <= m <= 930


def orb(bars, now, nowm, open_):
    """day-trader-skill 'trader-entry': 15-min opening range (09:15-09:30); trigger = first CLOSED 5-min bar closing beyond it (wick is not a trigger)."""
    rb = [b for b in bars if 555 <= b["m"] < 570]
    if len(rb) < 3: return None
    orh, orl, trig = max(b["h"] for b in rb), min(b["l"] for b in rb), None
    for b in bars:
        if b["m"] < 570 or b["m"] > 870 or b["t"] + 300 > now: continue
        sd = "BUY" if b["c"] > orh else "SHORT" if b["c"] < orl else None
        if sd:
            e = b["m"] + 5
            trig = dict(side=sd, time=f"{e // 60:02d}:{e % 60:02d}", price=round(b["c"], 2), late=bool(open_ and now - (b["t"] + 300) > 600)); break
    return dict(orh=round(orh, 2), orl=round(orl, 2), mid=round((orh + orl) / 2, 2), last=round(bars[-1]["c"], 2), trig=trig, expired=bool(not trig and nowm > 870))


def make_plan(o, side, ltp, vwap, capital, risk_pct, nowm, open_):
    """'trader-exit' + 'trader-risk': stop = opening-range midpoint, targets by R, then the risk gate."""
    short = side == "SHORT"; d = -1 if short else 1
    t = o and o["trig"] and o["trig"]["side"] == side and o["trig"]
    if o: entry, stop, rule = (t["price"] if t else (o["orl"] if short else o["orh"])), o["mid"], "Opening-range midpoint"
    else: entry, rule, stop = ltp, "VWAP", (min(max(vwap, ltp * 1.004) * 1.0005, ltp * 1.012) if short else max(min(vwap, ltp * 0.996) * 0.9995, ltp * 0.988))
    if abs(stop - entry) < entry * 0.002: stop = entry - d * entry * 0.002
    risk = abs(stop - entry)
    qty = min(int(capital * risk_pct / 100 / risk), int(capital / entry)) if risk else 0
    gate = [("Stop on correct side", True), (f"Loss ≤ ₹{int(capital * risk_pct / 100)}", qty > 0), ("Reward:risk ≥ 1:2", True), ("Within cash", qty * entry <= capital),
            ("Window 09:30-14:30", bool(open_ and 570 <= nowm <= 870))]
    return dict(entry=tick(entry), sl=tick(stop), targets=[tick(entry + d * risk * m) for m in (1.5, 2, 3)], qty=qty, risk=round(risk, 2), rule=rule, gate=gate)


def analyse(s, sec_name, sec_pc, short, capital, risk_pct):
    sym, ltp = s["symbol"], s["lastPrice"]
    side = "SHORT" if short else "BUY"; now, nowm, open_ = ist()
    try: bars = ybars(sym + ".NS")
    except Exception: bars = []
    try:
        q = nse("quote-equity", symbol=sym); vwap = q["priceInfo"].get("vwap") or ltp; name = q.get("info", {}).get("companyName", sym)
    except Exception:
        vv = sum(b["v"] for b in bars); vwap = sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in bars) / vv if vv else ltp; name = sym
    try: o = orb(bars, now, nowm, open_)
    except Exception: o = None
    t = o and o["trig"] and o["trig"]["side"] == side and o["trig"]
    st = "NO DATA" if not o else "TRIGGERED" if t else "OPPOSITE BREAK" if o["trig"] else "EXPIRED" if o["expired"] else "WAITING"
    A = ltp < vwap if short else ltp > vwap
    B = bool(t); C = (sec_pc < -0.3) if short else (sec_pc > 0.3)
    pl = make_plan(o, side, ltp, vwap, capital, risk_pct, nowm, open_)
    items, ns = news(name, sym); N = (ns * (-1 if short else 1)) >= 0
    hv = hist(sym) or {}; vr = round(s.get("totalTradedVolume", 0) / hv["avg"], 2) if hv.get("avg") else None
    V = bool(vr and vr >= 1.0)
    op = options(sym); O = bool(op and op["signal"] == (-1 if short else 1))
    cl, setups = hv.get("cl") or [], []
    if len(cl) >= 20:  # 'trader-scanner' daily setups
        ma = sum(cl[-20:]) / 20
        if ltp > max(cl[-20:]): setups.append("20-day closing-high breakout")
        if ltp < min(cl[-20:]): setups.append("20-day closing-low breakdown")
        if cl[-1] < ma <= ltp: setups.append("Reclaimed 20-DMA")
        if cl[-1] > ma >= ltp: setups.append("Lost 20-DMA")
    S2 = any(x in (("20-day closing-low breakdown", "Lost 20-DMA") if short else ("20-day closing-high breakout", "Reclaimed 20-DMA")) for x in setups)
    score = A + B + C + V + O + N + S2
    v = ("SHORT NOW" if short else "BUY NOW") if (A and B and score >= 5) else "WAIT FOR TRIGGER" if score >= 4 else "AVOID"
    if v.endswith("NOW") and t["late"]: v = "LATE (wait pullback)"
    if v.endswith("NOW") and not all(g[1] for g in pl["gate"]): v = "BLOCKED BY RISK GATE"
    return dict(symbol=sym, name=name, sector=sec_name, side=side, ltp=ltp, pchange=s["pChange"], volume=s.get("totalTradedVolume"), vwap=round(vwap, 2),
                orh=o and o["orh"], orl=o and o["orl"], mid=o and o["mid"], orb_status=st, trig=t or None, A=A, B=B, C=C, V=V, O=O, N=N, S2=S2, setups=setups,
                vr=vr, op=op, piv=hv.get("piv"), score=score, entry=pl["entry"], sl=pl["sl"], targets=pl["targets"], qty=pl["qty"], risk_per_share=pl["risk"],
                stop_rule=pl["rule"], gate=pl["gate"], news=items, news_score=ns, verdict=v)


IDX = {"NIFTY 50": "^NSEI", "SENSEX": "^BSESN", "BANK NIFTY": "^NSEBANK"}


def idx_item(it):
    name, ys = it; now, nowm, open_ = ist()
    try: o = orb(ybars(ys), now, nowm, open_)
    except Exception as e: return dict(name=name, error=str(e))
    if not o: return dict(name=name, error="Opening range forming / no data")
    pl = {s: make_plan(o, s, o["last"], o["last"], 100000, 1, nowm, open_) for s in ("BUY", "SHORT")}
    return dict(name=name, **o, plans={s: dict(entry=p["entry"], sl=p["sl"], t=p["targets"]) for s, p in pl.items()})


@app.route("/api/indices")
def api_idx():
    if _cache.get("idx") and time.time() - _cache["idx"][0] < 45: return jsonify(_cache["idx"][1])
    with ThreadPoolExecutor(3) as ex: items = list(ex.map(idx_item, IDX.items()))
    d = dict(items=items, checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%H:%M:%S IST"))
    _cache["idx"] = (time.time(), d)
    return jsonify(d)


def mv_item(r):
    nm = (r.get("meta") or {}).get("companyName") or r["symbol"]
    items, sc = news(nm, r["symbol"])
    return dict(symbol=r["symbol"], name=nm, ltp=r["lastPrice"], pchange=r["pChange"], volume=r.get("totalTradedVolume"), news=items, score=sc)


def scan(capital, risk_pct):
    ai = nse("allIndices")["data"]
    idx = {d["index"]: d for d in ai}
    sec = sorted([d for d in ai if d.get("key") == "SECTORAL INDICES"], key=lambda d: d["percentChange"])
    nf, nb = idx["NIFTY 50"]["percentChange"], idx.get("NIFTY BANK", {}).get("percentChange", 0)
    gr = sum(d["percentChange"] > 0 for d in sec) / (len(sec) or 1)
    bias = "BEARISH" if (nf <= -0.2 and gr <= 0.4) else "BULLISH" if (nf >= 0.2 and gr >= 0.6) else "NEUTRAL"
    now = datetime.now(timezone(timedelta(hours=5.5))); mins = now.hour * 60 + now.minute
    out = dict(bias=bias, nifty=nf, banknifty=nb, green_ratio=round(gr, 2), time=now.strftime("%d %b %H:%M IST"),
               market_open=now.weekday() < 5 and 555 <= mins <= 930,
               sectors=[dict(name=d["index"], pc=d["percentChange"]) for d in sec], trades=[], movers=[])
    try:
        rows = [r for r in nse("equity-stockIndices", index="NIFTY 500")["data"] if not r.get("priority")]
    except Exception:
        rows = []
    up = sorted([r for r in rows if r["pChange"] >= 2], key=lambda r: -r["pChange"])
    dn = sorted([r for r in rows if r["pChange"] <= -2], key=lambda r: r["pChange"])
    pick = up[:8] if bias == "BULLISH" else dn[:8] if bias == "BEARISH" else up[:4] + dn[:4]
    with ThreadPoolExecutor(6) as ex:
        fo, fb = ex.submit(options, "NIFTY", True), ex.submit(options, "BANKNIFTY", True)
        out["movers"] = list(ex.map(mv_item, pick))
        out["nifty_opt"], out["bank_opt"] = fo.result(), fb.result()
    if bias == "NEUTRAL": return out
    short = bias == "BEARISH"
    order = sec if short else sec[::-1]
    jobs = [(r, dict(index="MOVER >=2%", percentChange=nf)) for r in pick[:3]]
    seen = {r["symbol"] for r, _ in jobs}
    for sd, n in ((order[0], 3), (order[1], 2)):
        try: rs = [r for r in nse("equity-stockIndices", index=sd["index"])["data"] if not r.get("priority")]
        except Exception: continue
        rs = sorted([r for r in rs if (r["pChange"] <= -0.5 if short else r["pChange"] >= 0.5) and r["symbol"] not in seen], key=lambda r: r["pChange"], reverse=not short)
        jobs += [(r, sd) for r in rs[:n]]
    def run(j):
        r, sd = j
        try: return analyse(r, sd["index"], sd["percentChange"], short, capital, risk_pct)
        except Exception as e: out.setdefault("warnings", []).append(f"{r['symbol']}: {e}")
    with ThreadPoolExecutor(5) as ex:
        out["trades"] = [t for t in ex.map(run, jobs[:6]) if t]
    return out


FEEDS = ["https://www.moneycontrol.com/rss/buzzingstocks.xml", "https://www.moneycontrol.com/rss/marketreports.xml",
         "https://www.moneycontrol.com/rss/latestnews.xml", "https://www.moneycontrol.com/rss/business.xml"]
ALIAS = ("RELIANCE=Reliance;TCS=TCS;INFY=Infosys;HDFCBANK=HDFC Bank;ICICIBANK=ICICI Bank;SBIN=SBI|State Bank of India;AXISBANK=Axis Bank;KOTAKBANK=Kotak Mahindra Bank|Kotak Bank;"
         "BAJFINANCE=Bajaj Finance;LT=L&T|Larsen;ITC=ITC;HINDUNILVR=HUL|Hindustan Unilever;BHARTIARTL=Airtel;MARUTI=Maruti;TATAMOTORS=Tata Motors;TATASTEEL=Tata Steel;"
         "JSWSTEEL=JSW Steel;HINDALCO=Hindalco;VEDL=Vedanta;ADANIENT=Adani Enterprises;ADANIPORTS=Adani Ports;ONGC=ONGC;NTPC=NTPC;POWERGRID=Power Grid;COALINDIA=Coal India;"
         "SUNPHARMA=Sun Pharma;DRREDDY=Dr Reddy;CIPLA=Cipla;WIPRO=Wipro;HCLTECH=HCL Tech;TECHM=Tech Mahindra;M&M=Mahindra & Mahindra;TITAN=Titan;ASIANPAINT=Asian Paints;"
         "ULTRACEMCO=UltraTech;ETERNAL=Zomato|Eternal;PAYTM=Paytm;IRCTC=IRCTC;SAIL=SAIL;NMDC=NMDC;JINDALSTEL=Jindal Steel;DLF=DLF;YESBANK=Yes Bank;PNB=PNB|Punjab National Bank;"
         "BANKBARODA=Bank of Baroda;RELIANCE=रिलायंस;TATASTEEL=टाटा स्टील;INFY=इंफोसिस|इन्फोसिस;HDFCBANK=एचडीएफसी बैंक;ICICIBANK=आईसीआईसीआई बैंक;SBIN=एसबीआई|स्टेट बैंक;AXISBANK=एक्सिस बैंक;TCS=टीसीएस;WIPRO=विप्रो;BHARTIARTL=एयरटेल;MARUTI=मारुति;TATAMOTORS=टाटा मोटर्स;ADANIENT=अदाणी एंटरप्राइजेज|अडानी एंटरप्राइजेज;ONGC=ओएनजीसी;NTPC=एनटीपीसी;COALINDIA=कोल इंडिया;SUNPHARMA=सन फार्मा;ITC=आईटीसी;LT=एलएंडटी;TATAPOWER=टाटा पावर;VEDL=वेदांता;HINDALCO=हिंडाल्को;JSWSTEEL=जेएसडब्ल्यू स्टील;BAJFINANCE=बजाज फाइनेंस;KOTAKBANK=कोटक;HAL=HAL|Hindustan Aeronautics;BEL=Bharat Electronics;NATIONALUM=NALCO|National Aluminium;HINDCOPPER=Hindustan Copper")
_nm = {"t": 0, "p": []}
POS2 = "profit surge jump gain rally upgrade buy order win record beat strong growth bullish rise rises target dividend soar high expansion approval bags wins hike".split()
NEG2 = "loss fall falls drop slump downgrade sell probe fraud miss cut weak penalty plunge crash decline bearish debt raid tumble slip sinks lower warns ban default resign".split()


HI_POS = ["तेजी", "उछाल", "बढ़त", "मुनाफा", "खरीदारी", "रिकॉर्ड", "बंपर", "रैली", "सुधार", "मजबूत"]
HI_NEG = ["गिरावट", "टूटा", "टूटे", "नुकसान", "बिकवाली", "घाटा", "कमजोर", "फिसला", "धड़ाम", "लुढ़का"]


def senti(t):
    w = re.findall(r"[a-z]+", t.lower())
    sc = sum(any(x.startswith(k) for x in w) for k in POS2) - sum(any(x.startswith(k) for x in w) for k in NEG2)
    sc += sum(h in t for h in HI_POS) - sum(h in t for h in HI_NEG)
    return ("Positive" if sc > 0 else "Negative" if sc < 0 else "Neutral"), sc


def patterns():
    if _nm["p"] and time.time() - _nm["t"] < 3600: return _nm["p"]
    names = {}
    try:
        for r in nse("equity-stockIndices", index="NIFTY 500")["data"]:
            if r.get("priority"): continue
            n = re.sub(r"\b(limited|ltd\.?|corporation|corp\.?)\b|\(.*?\)", "", (r.get("meta") or {}).get("companyName") or "", flags=re.I).strip(" .")
            names[r["symbol"]] = ([n] if len(n) >= 5 else [], r["pChange"])
    except Exception:
        pass
    for a in ALIAS.split(";"):
        s, al = a.split("=")
        names.setdefault(s, ([], None))[0].extend(al.split("|"))
    p = [(s, re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(x) for x in al) + r")(?![A-Za-z])", re.I), pc) for s, (al, pc) in names.items() if al]
    _nm.update(p=p, t=time.time())
    return p


def ago(ts):
    m = int((time.time() - ts) / 60)
    return "just now" if m < 2 else f"{m} min ago" if m < 90 else f"{m // 60} h ago"


def clean(t): return re.sub(r'[<>"]', "", t or "").strip()


def safe(u):
    u = (u or "").strip()
    return u if re.fullmatch(r"https?://[^\s\"'<>]+", u) else "#"


def _grab_nse():
    """Official NSE corporate announcements (results, orders, board meetings...) = real stock-specific news straight from the exchange."""
    out, err = [], False
    try:
        j = nse("corporate-announcements", index="equities")
        for r in (j if isinstance(j, list) else j.get("data", []))[:80]:
            try: ts = datetime.strptime(r.get("an_dt") or r.get("sort_date"), "%d-%b-%Y %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=5.5))).timestamp()
            except Exception: continue
            if time.time() - 129600 <= ts <= time.time() + 3600:
                sy = re.sub(r"[^A-Z0-9&\-]", "", str(r.get("symbol", "")).upper())
                out.append(dict(title=clean(f'{sy}: {r.get("desc", "")} - {(r.get("attchmntText") or "")[:150]}'), link="https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol=" + sy, ts=ts, src="NSE Announcements", sym=sy))
    except Exception:
        err = True
    return "NSE Announcements", err, out


def _grab(a):
    src, u = a; out = []; err = False
    try:
        for i in ET.fromstring(requests.get(u, headers=H, timeout=8).content).iter("item"):
            t = clean(i.findtext("title"))
            try: ts = email.utils.parsedate_to_datetime(i.findtext("pubDate")).timestamp()
            except Exception: ts = 0
            if t and time.time() - 129600 <= ts <= time.time() + 3600:  # only the last 36 hours
                out.append(dict(title=t, link=safe(i.findtext("link")), ts=ts, src=clean(i.findtext("source")) or src))
    except Exception:
        err = True
    return src, err, out


def news_feed():
    G = lambda q: "https://news.google.com/rss/search?q=" + up.quote(q + " when:1d") + "&hl=en-IN&gl=IN&ceid=IN:en"
    srcs = [("Moneycontrol", u) for u in FEEDS] + [("Economic Times", "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms"),
            ("Mint", "https://www.livemint.com/rss/markets"), ("Business Standard", "https://www.business-standard.com/rss/markets-106.rss"),
            ("Hindu BusinessLine", "https://www.thehindubusinessline.com/markets/feeder/default.rss"), ("The Hindu", "https://www.thehindu.com/business/markets/feeder/default.rss"),
            ("Financial Express", "https://www.financialexpress.com/market/feed/"), ("Indian Express", "https://indianexpress.com/section/business/market/feed/"),
            ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5ENSEI&region=IN&lang=en-IN"), ("Yahoo Finance", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EBSESN&region=IN&lang=en-IN"), ("RBI", "https://www.rbi.org.in/pressreleases_rss.xml"), ("SEBI", "https://www.sebi.gov.in/sebirss.xml"),
            ("Zee Business", G("site:zeebiz.com stocks")), ("CNBC-TV18", G("site:cnbctv18.com stocks")), ("CNBC Awaaz", G("site:hindi.cnbctv18.com शेयर")), ("INDmoney", G("site:indmoney.com stocks")), ("Moneycontrol", G("site:moneycontrol.com F&O stocks")), ("NDTV Profit", G("site:ndtvprofit.com stocks")),
            ("Google News", G("Nifty today")), ("Google News", G("Bank Nifty")), ("Google News", G("FII DII India market")), ("Google News", G("Nifty Sensex stocks")), ("Google News", G("stocks to watch India")), ("Google News", G("site:moneycontrol.com stocks"))]
    seen, items, st = set(), [], {}
    with ThreadPoolExecutor(12) as ex:
        fs = [ex.submit(_grab, a) for a in srcs] + [ex.submit(_grab_nse)]
        for src, err, lst in [f.result() for f in fs]:
            s_ = st.setdefault(src, [0, True]); s_[0] += len(lst); s_[1] = s_[1] and err
            for x in lst:
                if x["title"] not in seen: seen.add(x["title"]); items.append(x)
    return sorted(items, key=lambda x: -x["ts"])[:100], st


@app.route("/api/pulse")
def api_pulse():
    if _cache.get("pu") and time.time() - _cache["pu"][0] < 40: return jsonify(_cache["pu"][1])
    def sf(f):
        try: return f()
        except Exception: return None
    with ThreadPoolExecutor(4) as ex:
        fn, fb = ex.submit(options, "NIFTY", True), ex.submit(options, "BANKNIFTY", True)
        ff, fi = ex.submit(sf, lambda: nse("fiidiiTradeReact")), ex.submit(sf, lambda: nse("allIndices"))
        no, bo, fd, ai = fn.result(), fb.result(), ff.result(), fi.result()
    vix = next(({"last": x["last"], "pc": x["percentChange"]} for x in (ai or {}).get("data", []) if x["index"] == "INDIA VIX"), None)
    fii = [dict(cat=r.get("category"), date=r.get("date"), buy=r.get("buyValue"), sell=r.get("sellValue"), net=r.get("netValue")) for r in fd] if isinstance(fd, list) else None
    d = dict(vix=vix, nifty=no, bank=bo, fii=fii, checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%d %b %Y %H:%M:%S IST"))
    _cache["pu"] = (time.time(), d)
    return jsonify(d)


def news_payload():
    if _cache.get("news") and time.time() - _cache["news"][0] < 30: return _cache["news"][1]
    pats, ist = patterns(), timezone(timedelta(hours=5.5))
    out = []
    fd, st = news_feed()
    for x in fd:
        sent, sc = senti(x["title"])
        out.append(dict(title=x["title"], link=x["link"], sentiment=sent, score=sc, stocks=([dict(symbol=x["sym"], pc=None)] if x.get("sym") else []) + [dict(symbol=s, pc=pc) for s, r, pc in pats if r.search(x["title"]) and s != x.get("sym")][:3],
                        time=datetime.fromtimestamp(x["ts"], ist).strftime("%d %b %Y %H:%M"), ago=ago(x["ts"]), src=x["src"], ts=x["ts"]))
    d = dict(items=out, sources=[dict(name=k, n=v[0], err=v[1]) for k, v in st.items()], checked=datetime.now(ist).strftime("%d %b %Y %H:%M:%S IST"))
    _cache["news"] = (time.time(), d)
    return d


@app.route("/api/news")
def api_news(): return jsonify(news_payload())


@app.route("/api/newstrades")
def api_newstrades():
    """Stocks with fresh Positive/Negative news whose price is moving the same way -> ready trade plan (entry / SL / T1-T3 / qty)."""
    try: cap, rk = float(request.args.get("capital", 100000)), float(request.args.get("risk", 1))
    except ValueError: return jsonify(error="Chukicha input")
    key = ("nt", cap, rk)
    if _cache.get(key) and time.time() - _cache[key][0] < 25: return jsonify(_cache[key][1])
    nd, now, by = news_payload(), time.time(), {}
    for x in nd["items"]:
        w = (2 if now - x["ts"] < 7200 else 1 if now - x["ts"] < 43200 else .5) * (1.5 if x["src"] == "NSE Announcements" else 1)
        for st in x["stocks"]:
            b = by.setdefault(st["symbol"], dict(n=0, net=0, off=False, heads=[]))
            b["n"] += 1; b["net"] += (1 if x["score"] > 0 else -1 if x["score"] < 0 else 0) * w; b["off"] = b["off"] or x["src"] == "NSE Announcements"
            if len(b["heads"]) < 4: b["heads"].append(dict(title=x["title"], link=x["link"], sentiment=x["sentiment"], src=x["src"], ago=x["ago"]))
    try: nf = next(x["percentChange"] for x in nse("allIndices")["data"] if x["index"] == "NIFTY 50")
    except Exception: nf = 0
    try: rows = {r["symbol"]: r for r in nse("equity-stockIndices", index="NIFTY 500")["data"] if not r.get("priority")}
    except Exception: rows = {}
    cands = sorted([(k, b) for k, b in by.items() if abs(b["net"]) >= 1], key=lambda kb: -abs(kb[1]["net"]))[:12]
    jobs = [(k, b, rows[k]) for k, b in cands if k in rows][:8]
    only = [dict(symbol=k, net=round(b["net"], 1), heads=b["heads"][:2]) for k, b in cands if k not in rows][:6]
    def run(j):
        k, b, r = j; sh = b["net"] < 0
        try: t = analyse(r, "NEWS", nf, sh, cap, rk)
        except Exception: return None
        conf = r["pChange"] < 0 if sh else r["pChange"] > 0
        am = (nf < -0.3 and not sh) or (nf > 0.3 and sh); strong = abs(b["net"]) >= 2 and conf and t["A"]
        if not conf: v = "AVOID (price not confirming)"
        elif t["B"] and strong:
            v = "SHORT NOW" if sh else "BUY NOW"
            if t["trig"] and t["trig"]["late"]: v = "LATE (wait pullback)"
            elif not all(g[1] for g in t["gate"]): v = "BLOCKED BY RISK GATE"
            elif am and not b["off"]: v = "WAIT FOR TRIGGER"
        elif strong or t["A"]: v = "WAIT FOR TRIGGER"
        else: v = "AVOID"
        return dict(t, verdict=v, news_net=round(b["net"], 1), news_n=b["n"], official=b["off"], heads=b["heads"][:3], confirm=conf, against_mkt=am)
    with ThreadPoolExecutor(5) as ex: trades = [t for t in ex.map(run, jobs) if t]
    rk_ = lambda t: (0 if t["verdict"].endswith("NOW") else 1 if t["verdict"].startswith(("LATE", "BLOCKED")) else 2 if t["verdict"].startswith("WAIT") else 3, not t["confirm"], -abs(t["news_net"]))
    d = dict(trades=sorted(trades, key=rk_), news_only=only, nifty=nf, price_ok=bool(rows), n_news=len(nd["items"]), checked=nd["checked"])
    _cache[key] = (time.time(), d)
    return jsonify(d)


COMM = {"GOLD": dict(sym="GC=F", unit="USD/oz", q="gold price", kw=("gold",)), "SILVER": dict(sym="SI=F", unit="USD/oz", q="silver price", kw=("silver",)),
        "CRUDE OIL (WTI)": dict(sym="CL=F", unit="USD/bbl", q="crude oil price", kw=("crude", "oil", "opec", "brent"))}
CFEEDS = ["https://economictimes.indiatimes.com/markets/commodities/rssfeeds/1808152121.cms", "https://oilprice.com/rss/main", "https://www.mining.com/feed/", "https://www.investing.com/rss/news_11.rss", "https://www.fxstreet.com/rss/news"]
UPW = "ris rall surg jump gain higher climb soar record bullish rebound firm tension sanction draw haven".split()
DNW = "fall fell drop slip slump lower declin tumble plung bearish weak pressure glut build oversuppl ceasefire sink".split()


def csenti(t):
    w = re.findall(r"[a-z]+", t.lower())
    return sum(any(x.startswith(k) for x in w) for k in UPW) - sum(any(x.startswith(k) for x in w) for k in DNW)


def comm_news(c):
    items, seen = [], set()
    for u in ["https://news.google.com/rss/search?q=" + up.quote(c["q"] + " when:1d") + "&hl=en-IN&gl=IN&ceid=IN:en", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=" + up.quote(c["sym"]) + "&region=US&lang=en-US"] + CFEEDS:
        try:
            for i in ET.fromstring(requests.get(u, headers=H, timeout=8).content).iter("item"):
                t = clean(i.findtext("title"))
                if not t or t in seen or ("news.google" not in u and "yahoo" not in u and not any(k in t.lower() for k in c["kw"])): continue
                seen.add(t)
                try: ts = email.utils.parsedate_to_datetime(i.findtext("pubDate")).timestamp()
                except Exception: ts = 0
                items.append(dict(title=t, link=safe(i.findtext("link")), ts=ts, src=clean(i.findtext("source")) or dom(u), score=csenti(t)))
        except Exception:
            pass
    ist = timezone(timedelta(hours=5.5))
    items = sorted([x for x in items if time.time() - 259200 <= x["ts"] <= time.time() + 3600], key=lambda x: -x["ts"])[:8]
    for x in items: x["time"] = datetime.fromtimestamp(x["ts"], ist).strftime("%d %b %Y %H:%M") + " · " + ago(x["ts"])
    return items


def comm_price(c):
    j = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + up.quote(c["sym"]) + "?interval=5m&range=1d", headers=H, timeout=8).json()["chart"]["result"][0]
    m, q = j["meta"], j["indicators"]["quote"][0]
    cl, vw, vs = [], 0, 0
    for x, v in zip(q["close"], q["volume"]):
        if x is None: continue
        cl.append(x); vw += x * (v or 0); vs += v or 0
    def ema(a, n):
        k, e = 2 / (n + 1), a[0]
        for x in a[1:]: e = x * k + e * (1 - k)
        return e
    price = m["regularMarketPrice"]; prev = m.get("chartPreviousClose") or m.get("previousClose") or cl[0]
    return dict(price=round(price, 2), chg=round((price - prev) / prev * 100, 2), vwap=round(vw / vs if vs else sum(cl) / len(cl), 2),
                e9=ema(cl, 9), e21=ema(cl, 21), high=m.get("regularMarketDayHigh"), low=m.get("regularMarketDayLow"))


def comm(item):
    name, c = item
    with ThreadPoolExecutor(2) as ex:
        fn = ex.submit(comm_news, c); fp = ex.submit(comm_price, c)
        news_ = fn.result()
        try: p = fp.result()
        except Exception: p = None
    ns = sum(x["score"] for x in news_[:5]); why = []; sc = 0
    if p:
        for ok, up_, dn_ in ((p["chg"] >= 0.3, "Up " + str(p["chg"]) + "% vs prev close", None), (p["chg"] <= -0.3, None, "Down " + str(p["chg"]) + "% vs prev close"),
                             (p["price"] > p["vwap"], "Price above VWAP", None), (p["price"] < p["vwap"], None, "Price below VWAP"),
                             (p["e9"] > p["e21"], "EMA9 > EMA21 (5-min uptrend)", None), (p["e9"] < p["e21"], None, "EMA9 < EMA21 (5-min downtrend)")):
            if ok: sc += 1 if up_ else -1; why.append(up_ or dn_)
    if ns: sc += 1 if ns > 0 else -1; why.append("News " + ("positive" if ns > 0 else "negative") + f" ({ns:+d})")
    d = "UP" if sc >= 2 else "DOWN" if sc <= -2 else "SIDEWAYS"
    return dict(name=name, unit=c["unit"], p=p and {k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()}, direction=d, score=sc, why=why, news=news_, price_ok=bool(p))


@app.route("/api/commodities")
def api_comm():
    if _cache.get("comm") and time.time() - _cache["comm"][0] < 60: return jsonify(_cache["comm"][1])
    with ThreadPoolExecutor(3) as ex: items = list(ex.map(comm, COMM.items()))
    d = dict(items=items, checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%H:%M:%S IST"))
    _cache["comm"] = (time.time(), d)
    return jsonify(d)


def ybars_days(ys):
    j = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + up.quote(ys) + "?interval=5m&range=60d", headers=H, timeout=20).json()["chart"]["result"][0]
    off, q, days = j["meta"].get("gmtoffset", 19800), j["indicators"]["quote"][0], {}
    for t, h, l, c in zip(j["timestamp"], q["high"], q["low"], q["close"]):
        if None in (h, l, c): continue
        days.setdefault((t + off) // 86400, []).append(dict(m=((t + off) % 86400) // 60, h=h, l=l, c=c))
    return days


def _trade(bars, i, sd, orh, orl, mid, cost):
    """One ORB trade: entry = close of bar i, SL = range midpoint, 50% at 1.5R then SL to entry, rest at 3R, flat by 15:15. SL is assumed hit first if SL and target share a bar."""
    b = bars[i]; d, entry = (1 if sd == "BUY" else -1), b["c"]
    sl0 = mid if abs(mid - entry) >= entry * 0.002 else entry - d * entry * 0.002
    risk = abs(entry - sl0); t1, t3 = entry + d * 1.5 * risk, entry + d * 3 * risk
    sl, half, pts, why, xt, xp, t1t, xi = sl0, False, None, "", None, None, None, None
    for j in range(i + 1, len(bars)):
        x = bars[j]
        if x["m"] > 910: break
        e5 = x["m"] + 5; tm = f"{e5 // 60:02d}:{e5 % 60:02d}"
        hs, h1, h3 = (x["l"] <= sl, x["h"] >= t1, x["h"] >= t3) if d == 1 else (x["h"] >= sl, x["l"] <= t1, x["l"] <= t3)
        if not half:
            if hs: pts, why, xt, xp, xi = -risk, "Stop loss hit", tm, sl, j; break
            if h1:
                half, sl, t1t = True, entry, tm
                if h3: pts, why, xt, xp, xi = 2.25 * risk, "T1 + T3 hit", tm, t3, j; break
        else:
            if hs: pts, why, xt, xp, xi = 0.75 * risk, "T1 booked, rest stopped at entry", tm, entry, j; break
            if h3: pts, why, xt, xp, xi = 2.25 * risk, "T1 booked, T3 hit", tm, t3, j; break
    if pts is None:
        late = [j for j in range(i + 1, len(bars)) if bars[j]["m"] <= 910]; xi = late[-1] if late else i; xp = bars[xi]["c"] if late else entry
        pts = 0.75 * risk + 0.5 * (xp - entry) * d if half else (xp - entry) * d
        why, xt = ("T1 booked, rest exited 15:15" if half else "Time exit 15:15"), "15:15"
    mm = lambda z: int(z[:2]) * 60 + int(z[3:])
    legs = ([(1.0, xp, mm(xt))] if why == "Stop loss hit" else [(.5, t1, mm(xt)), (.5, t3, mm(xt))] if why == "T1 + T3 hit" else [(.5, t1, mm(t1t)), (.5, entry, mm(xt))] if why == "T1 booked, rest stopped at entry"
            else [(.5, t1, mm(t1t)), (.5, t3, mm(xt))] if why == "T1 booked, T3 hit" else [(.5, t1, mm(t1t)), (.5, xp, 915)] if why.startswith("T1 booked") else [(1.0, xp, 915)])
    net = pts - entry * cost / 100; e = b["m"] + 5
    return dict(side=sd, time=f"{e // 60:02d}:{e % 60:02d}", why_in=("closed above OR High " + str(round(orh, 2))) if sd == "BUY" else ("closed below OR Low " + str(round(orl, 2))),
                entry=round(entry, 2), sl=round(sl0, 2), t1=round(t1, 2), t3=round(t3, 2), risk=round(risk, 2), t1_time=t1t, exit_time=xt, exit_price=round(xp, 2), why=why, entry_m=e,
                exit_m=max(m for _, _, m in legs), legs=legs, pts=round(pts, 2), net_pts=round(net, 2), R=round(net / risk, 2)), xi


def sim_day_multi(bars, sides, cost, maxre, fresh=True):
    """Repeats the same ORB rule through the day: after a trade exits, a NEW trade needs a fresh breakout (price must close back inside the range first)."""
    rb = [b for b in bars if 555 <= b["m"] < 570]
    if len(rb) < 3: return []
    orh, orl = max(b["h"] for b in rb), min(b["l"] for b in rb); mid = (orh + orl) / 2
    out, armed, free, i = [], True, 570, 0
    while i < len(bars) and len(out) < maxre:
        b = bars[i]
        if b["m"] < free or b["m"] > 870: i += 1; continue
        if not armed:
            if orl <= b["c"] <= orh: armed = True
            i += 1; continue
        sd = "BUY" if b["c"] > orh else "SHORT" if b["c"] < orl else None
        if not sd or sd not in sides: i += 1; continue
        t, xi = _trade(bars, i, sd, orh, orl, mid, cost); out.append(t); free = bars[xi]["m"] + 5; armed = not fresh; i = xi + 1
    return out


def bt_stats(trs, per):
    if not trs: return dict(n=0)
    rs, ps = [t["R"] for t in trs], [t["pnl"] for t in trs]
    cum = pk = dd = cr = pr = ddr = 0
    for r, p in zip(rs, ps):
        cum += r; pk = max(pk, cum); dd = max(dd, pk - cum); cr += p; pr = max(pr, cr); ddr = max(ddr, pr - cr)
    gl = abs(sum(r for r in rs if r < 0))
    return dict(n=len(rs), win=round(100 * sum(r > 0 for r in rs) / len(rs), 1), avg=round(sum(rs) / len(rs), 2), total=round(sum(rs), 2),
                pf=round(sum(r for r in rs if r > 0) / gl, 2) if gl else None, dd=round(dd, 2), pnl=int(sum(ps)), ddr=int(ddr))


IDXK = {"NIFTY": ("wkTue", 50, 75), "NIFTY50": ("wkTue", 50, 75), "SENSEX": ("wkThu", 100, 20), "BANKNIFTY": ("monTue", 100, 30)}


def exp_for(d, kind):
    if kind in ("wkTue", "wkThu"): return d + timedelta(days=((1 if kind == "wkTue" else 3) - d.weekday()) % 7)
    def lt(y, m):
        x = (datetime(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).date()
        while x.weekday() != 1: x -= timedelta(days=1)
        return x
    e = lt(d.year, d.month)
    return e if e >= d else lt(d.year + (d.month == 12), d.month % 12 + 1)


def opt_trade(t, dk, name, iv, lot_o, ocost):
    """Estimate the option leg of a backtest trade: BUY signal -> buy ATM CALL, SHORT signal -> buy ATM PUT. Premiums come from Black-Scholes (assumed IV), repriced at each exit time."""
    kind, step, dlot = IDXK.get(name, ("monTue", None, LOTS_STK.get(name))); entry = t["entry"]; call = t["side"] == "BUY"; lot = lot_o or dlot
    step = step or (2.5 if entry < 100 else 5 if entry < 250 else 10 if entry < 1000 else 20 if entry < 2000 else 50 if entry < 5000 else 100)
    K = round(entry / step) * step; d = datetime.utcfromtimestamp(dk * 86400).date(); ex = datetime.combine(exp_for(d, kind), datetime.min.time()).replace(hour=15, minute=30); day0 = datetime.combine(d, datetime.min.time())
    val = lambda S, m: max(0.05, bs(S, K, max((ex - (day0 + timedelta(minutes=m))).total_seconds(), 1800) / (365 * 86400), iv, call)[0])
    LB = {"Stop loss hit": ["Stop loss"], "T1 + T3 hit": ["T1 target", "T3 target"], "T1 booked, rest stopped at entry": ["T1 target", "SL at entry (breakeven)"], "T1 booked, T3 hit": ["T1 target", "T3 target"], "T1 booked, rest exited 15:15": ["T1 target", "Time exit 15:15"], "Time exit 15:15": ["Time exit 15:15"]}
    lab = LB.get(t["why"]) or ["Exit"] * len(t["legs"])
    em = t["entry_m"]; ep = val(entry, em); xp = sum(f * val(S, m) for f, S, m in t["legs"]); pu = xp - ep; pnl = pu * lot - ocost
    return dict(call=f"BUY {name} {K:g} {'CE' if call else 'PE'}", type="CE" if call else "PE", strike=K, expiry=ex.strftime("%d %b %Y"), iv=round(iv * 100, 1), lot=lot, entry_prem=round(ep, 2),
                sl_prem=round(val(t["sl"], em), 2), t1_prem=round(val(t["t1"], em), 2), t3_prem=round(val(t["t3"], em), 2), exit_prem=round(xp, 2), pnl_unit=round(pu, 2), pnl_lot=round(pnl), pct=round(pu / ep * 100, 1), invested=round(ep * lot),
                held=t["exit_m"] - em, exit_legs=[dict(frac=f, label=lab[i], time=f"{m // 60:02d}:{m % 60:02d}", spot=round(S, 2), prem=round(val(S, m), 2)) for i, (f, S, m) in enumerate(t["legs"])])


def bt_one(a):
    name, ys, sides, cost, per, cash, ivo, lot_o, ocost, maxre, fresh = a
    if name not in IDXK and name not in LOTS_STK and not lot_o: return dict(name=name, error="Lot size nahi: Lot box madhe tak"), []
    try: days = ybars_days(ys)
    except Exception as e: return dict(name=name, error=str(e)), []
    rets = []
    for dk in days:
        cs = [b["c"] for b in days[dk]]; rets += [math.log(cs[i] / cs[i - 1]) for i in range(1, len(cs)) if cs[i - 1] > 0 and cs[i] > 0]
    rv = statistics.pstdev(rets) * math.sqrt(75 * 252) if len(rets) > 50 else 0.2
    iv = ivo / 100 if ivo else min(max(rv * 1.1, 0.12 if name in IDXK else 0.18), 0.8)
    trs = []
    for dk in sorted(days):
        for t in sim_day_multi(days[dk], sides, cost, maxre, fresh):
            q = int(per / t["risk"]) if t["risk"] else 0
            if cash: q = min(q, int(cash / t["entry"]))
            trs.append(dict(t, symbol=name, ts=dk, date=datetime.utcfromtimestamp(dk * 86400).strftime("%d %b %Y"), qty=q, pnl=round(t["net_pts"] * q), opt=opt_trade(t, dk, name, iv, lot_o, ocost)))
    return dict(name=name, days=len(days), iv=round(iv * 100, 1), lot=lot_o or IDXK.get(name, (0, 0, LOTS_STK.get(name)))[2], expiry_rule=IDXK.get(name, ('monthly last Tue',))[0].replace('wkTue', 'weekly Tue').replace('wkThu', 'weekly Thu').replace('monTue', 'monthly last Tue')), trs


LOTS_STK = {"RELIANCE": 500, "HDFCBANK": 550, "ICICIBANK": 700, "SBIN": 750, "TATASTEEL": 5500, "INFY": 400, "TCS": 175, "AXISBANK": 625, "ITC": 1600, "LT": 175}


def opt_stats(ts):
    if not ts: return dict(n=0)
    ps = [t["pnl_opt"] for t in ts]; cum = pk = dd = 0
    for p in ps: cum += p; pk = max(pk, cum); dd = max(dd, pk - cum)
    w, l = [p for p in ps if p > 0], [p for p in ps if p <= 0]
    return dict(n=len(ps), win=round(100 * len(w) / len(ps), 1), total=round(sum(ps)), avg=round(sum(ps) / len(ps)), best=round(max(ps)), worst=round(min(ps)), dd=round(dd), pf=round(sum(w) / abs(sum(l)), 2) if l and sum(l) else None)


def portfolio(trades, cap, rk, maxday, ocost, mode="daily"):
    """Walk every day in time order with a real cash balance: a trade is taken only if its premium x lot fits in free cash and the day's trade cap is not reached."""
    by, eq, taken, skipped, days = {}, cap, [], {}, []
    for t in trades: by.setdefault(t["ts"], []).append(t)
    for dk in sorted(by):
        start, realized, op, n = (eq if mode == "strict" else cap), 0, [], 0
        for t in sorted(by[dk], key=lambda t: (t["entry_m"], t["symbol"])):
            keep = []
            for p in op:
                if p["exit_m"] <= t["entry_m"]: realized += p["pnl_opt"]
                else: keep.append(p)
            op = keep; o = t["opt"]; c1 = o["entry_prem"] * o["lot"]; cash = start + realized - sum(p["invested"] for p in op)
            if n >= maxday: skipped["max trades/day"] = skipped.get("max trades/day", 0) + 1; continue
            if mode != "off" and c1 > cash: skipped["not enough capital"] = skipped.get("not enough capital", 0) + 1; continue
            rl = max(o["entry_prem"] - o["sl_prem"], 0.05) * o["lot"]; lots = 1 if mode == "off" else max(1, min(int(start * rk / 100 / rl), int(cash // c1)))
            tt = dict(t, lots=lots, pnl_opt=round(o["pnl_unit"] * o["lot"] * lots - ocost * lots), invested=round(c1 * lots), slrisk=round(rl * lots / start * 100, 1)); op.append(tt); taken.append(tt); n += 1
        for p in op: realized += p["pnl_opt"]
        eq += realized
        days.append(dict(date=datetime.utcfromtimestamp(dk * 86400).strftime("%d %b %Y"), ts=dk, pnl=round(realized), n=n, wins=sum(1 for x in taken if x["ts"] == dk and x["pnl_opt"] > 0), end=round(eq)))
    return taken, skipped, days, eq


@app.route("/api/backtest")
def api_bt():
    al = {"NIFTY": "^NSEI", "NIFTY50": "^NSEI", "SENSEX": "^BSESN", "BANKNIFTY": "^NSEBANK"}
    syms = [x for x in re.split(r"[,\s]+", request.args.get("symbols", "NIFTY,SENSEX,BANKNIFTY").upper()) if re.fullmatch(r"[A-Z0-9&\-]{1,20}", x)][:10]
    sd = request.args.get("side", "both"); sides = ("BUY", "SHORT") if sd == "both" else (sd.upper(),)
    try: cost, cap, rk = float(request.args.get("cost", 0.05)), float(request.args.get("capital", 10000)), float(request.args.get("risk", 1))
    except ValueError: return jsonify(error="Chukicha input")
    maxday, maxre, ocost = request.args.get("maxday", 8, type=int), request.args.get("reent", 6, type=int), request.args.get("ocost", 60, type=float); per = cap * rk / 100
    if not syms: return jsonify(error="Symbol dya (jase NIFTY, SENSEX, TATASTEEL)")
    with ThreadPoolExecutor(5) as ex: res = list(ex.map(bt_one, [(s, al.get(s, s + ".NS"), sides, cost, per, None if s in al else cap, request.args.get("iv", type=float), request.args.get("lot", type=int), ocost, maxre, request.args.get("fresh", "0") != "0") for s in syms]))
    taken, skipped, days, final = portfolio([t for _, ts in res for t in ts], cap, rk, maxday, ocost, request.args.get("cm", "off"))
    pk, dd = cap, 0
    for x in days: pk = max(pk, x["end"]); dd = max(dd, pk - x["end"])
    per_sym = [dict(m, **bt_stats([t for t in taken if t["symbol"] == m["name"]], per)) for m, _ in res]
    return jsonify(total=bt_stats(taken, per), per=per, symbols=per_sym, trades=taken[-1000:], curve=[sum(t["pnl"] for t in taken[:i + 1]) for i in range(len(taken))], opt_total=dict(opt_stats(taken), final=round(final), dd_eq=round(dd), green=sum(x["pnl"] > 0 for x in days), red=sum(x["pnl"] < 0 for x in days), days=len(days)),
                   opt_curve=[sum(t["pnl_opt"] for t in taken[:i + 1]) for i in range(len(taken))], days=days, skipped=skipped, skipped_n=sum(skipped.values()), cap=cap, maxday=maxday, mode=request.args.get("cm", "off"), fresh=request.args.get("fresh", "0") != "0", first=days[0]["date"] if days else None, last=days[-1]["date"] if days else None)


@app.route("/api/breadth")
def api_breadth():
    """Advances / Declines / Unchanged for every NSE index, from NSE's allIndices (official index breadth)."""
    if _cache.get("br") and time.time() - _cache["br"][0] < 25: return jsonify(_cache["br"][1])
    try: j = nse("allIndices")
    except Exception as e: return jsonify(error=str(e))
    num = lambda v: int(float(v or 0))
    items = [dict(name=d["index"], key=d.get("key", ""), a=num(d.get("advances")), d=num(d.get("declines")), u=num(d.get("unchanged")), pc=d.get("percentChange"), last=d.get("last"))
             for d in j["data"] if d.get("advances") is not None and (num(d.get("advances")) + num(d.get("declines")) + num(d.get("unchanged"))) > 0]
    out = dict(items=items, ts=j.get("timestamp"), checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%H:%M:%S IST"))
    _cache["br"] = (time.time(), out)
    return jsonify(out)


SG = {"NIFTY": ("^NSEI", "NIFTYBEES.NS"), "BANKNIFTY": ("^NSEBANK", "BANKBEES.NS")}


def y1m(ys):
    j = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/" + up.quote(ys) + "?interval=1m&range=5d", headers=H, timeout=15).json()["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    return {t: (o, h, l, c, v or 0) for t, o, h, l, c, v in zip(j["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])}, j["meta"].get("gmtoffset", 19800)


def sg_bars(idx, etf, off):
    """1-min index bars -> 3-min bars (09:15 buckets). Volume comes from the matching ETF (index itself has no volume)."""
    out = {}
    for t in sorted(idx):
        o, h, l, c, _ = idx[t]
        if None in (o, h, l, c): continue
        loc = t + off; m = (loc % 86400) // 60
        if not 555 <= m < 930: continue
        k = (loc // 86400, (m - 555) // 3)
        b = out.setdefault(k, dict(day=k[0], m=555 + k[1] * 3, o=o, h=h, l=l, c=c, v=0))
        b["h"], b["l"], b["c"] = max(b["h"], h), min(b["l"], l), c
        b["v"] += (etf.get(t) or (0, 0, 0, 0, 0))[4]
    return [out[k] for k in sorted(out)]


def sg_calc(bars, atrn, mult, volm):
    ema = atr = up1 = dn1 = None; trend, k, pv, vv = 1, 2 / 22, 0, 0
    for i, b in enumerate(bars):
        c = b["c"]; ema = c if ema is None else c * k + ema * (1 - k)
        pc = bars[i - 1]["c"] if i else c
        tr = max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)); atr = tr if atr is None else (atr * (atrn - 1) + tr) / atrn
        hl2 = (b["h"] + b["l"]) / 2; u, d = hl2 - mult * atr, hl2 + mult * atr
        if i:
            if pc > up1: u = max(u, up1)
            if pc < dn1: d = min(d, dn1)
            trend = 1 if (trend == -1 and c > dn1) else -1 if (trend == 1 and c < up1) else trend
        up1, dn1 = u, d
        if i == 0 or b["day"] != bars[i - 1]["day"]: pv = vv = 0
        tp = (b["h"] + b["l"] + c) / 3; pv += tp * b["v"]; vv += b["v"]
        w = bars[max(0, i - 19):i + 1]; sv = sum(x["v"] for x in w); pw = bars[max(0, i - 20):i]
        va = sum(x["v"] for x in pw) / len(pw) if pw else 0
        b.update(ema=ema, st=u if trend == 1 else d, vwap=pv / vv if vv else tp, vwma=sum(x["c"] * x["v"] for x in w) / sv if sv else c, va=va, vok=bool(va and b["v"] > volm * va))


def sg_checks(b):
    c = b["c"]
    return {s: [c > b["ema"] if s == "BUY" else c < b["ema"], c > b["vwap"] if s == "BUY" else c < b["vwap"], c > b["vwma"] if s == "BUY" else c < b["vwma"],
                c > b["st"] if s == "BUY" else c < b["st"], b["vok"]] for s in ("BUY", "SELL")}


def sg_signal(db, now, off):
    """One signal per day: first CLOSED 3-min bar (09:31-15:00) where price is on one side of EMA21, VWAP, VWMA20, Supertrend and volume is strong."""
    for i, b in enumerate(db):
        end = b["m"] + 3
        if b["day"] * 86400 + end * 60 - off > now or not 571 <= end <= 900: continue
        ch = sg_checks(b)
        sd = "BUY" if all(ch["BUY"]) else "SELL" if all(ch["SELL"]) else None
        if not sd: continue
        d = 1 if sd == "BUY" else -1; entry, sl = round(b["c"], 2), round(b["st"], 2); risk = round(abs(entry - sl), 2); tg = round(entry + d * risk, 2)
        st, last = "OPEN", db[-1]["c"]
        for x in db[i + 1:]:
            if (x["l"] <= sl) if d == 1 else (x["h"] >= sl): st = "SL HIT"; break
            if (x["h"] >= tg) if d == 1 else (x["l"] <= tg): st = "TARGET HIT"; break
        pts = -risk if st == "SL HIT" else risk if st == "TARGET HIT" else (last - entry) * d
        return dict(i=i, side=sd, time=f"{end // 60:02d}:{end % 60:02d}", entry=entry, sl=sl, target=tg, risk=risk, status=st, pts=round(pts, 2))
    return None


@app.route("/api/singhal")
def api_sg():
    name = request.args.get("symbol", "NIFTY").upper(); ys, es = SG.get(name, SG["NIFTY"])
    try: atrn, mult, volm = max(2, int(request.args.get("atr", 10))), float(request.args.get("mult", 3)), float(request.args.get("vol", 1))
    except ValueError: return jsonify(error="Chukicha input")
    key = ("sg", name, atrn, mult, volm)
    if _cache.get(key) and time.time() - _cache[key][0] < 20: return jsonify(_cache[key][1])
    try:
        with ThreadPoolExecutor(2) as ex:
            fi, fe = ex.submit(y1m, ys), ex.submit(y1m, es)
            idx, off = fi.result()
            try: etf = fe.result()[0]
            except Exception: etf = {}
    except Exception as e:
        return jsonify(error="Yahoo data nakarla: " + str(e)[:120])
    bars = sg_bars(idx, etf, off)
    if len(bars) < 30: return jsonify(error="Data kami ahe (market band / holiday?)")
    sg_calc(bars, atrn, mult, volm)
    now, days = time.time(), sorted({b["day"] for b in bars})
    hist = []
    for dk in days:
        db = [b for b in bars if b["day"] == dk]
        hist.append(dict(date=datetime.utcfromtimestamp(dk * 86400).strftime("%d %b %Y"), sig=sg_signal(db, now, off), close=round(db[-1]["c"], 2), bars=len(db)))
    tb = [b for b in bars if b["day"] == days[-1]]; last = tb[-1]; ch = sg_checks(last)
    nowm = int((now + off) % 86400 // 60); r2 = lambda a: [round(x, 2) for x in a]
    sig = hist[-1]["sig"]
    out = dict(name=name, today=dict(date=hist[-1]["date"], sig=sig), checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%d %b %Y %H:%M:%S IST"), volume_proxy=bool(etf),
               live=dict(price=round(last["c"], 2), bar=f"{last['m'] // 60:02d}:{last['m'] % 60:02d}", ema=round(last["ema"], 2), vwap=round(last["vwap"], 2), vwma=round(last["vwma"], 2), st=round(last["st"], 2),
                         vol=last["v"], vol_avg=round(last["va"]), window=bool(571 <= nowm <= 900), buy=ch["BUY"], sell=ch["SELL"]),
               chart=dict(t=[f"{(b['m'] + 3) // 60:02d}:{(b['m'] + 3) % 60:02d}" for b in tb], c=r2([b["c"] for b in tb]), ema=r2([b["ema"] for b in tb]), vwap=r2([b["vwap"] for b in tb]),
                          vwma=r2([b["vwma"] for b in tb]), st=r2([b["st"] for b in tb]), sig=sig), history=hist[:-1][::-1])
    _cache[key] = (time.time(), out)
    return jsonify(out)


N_ = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
_fo, _lot = {"t": 0, "r": {}}, {"t": 0, "rows": None}


def bs(S, K, T, iv, call, r=0.065):
    """Black-Scholes price and delta (used to estimate option premium at the stock's SL / target levels)."""
    if T <= 0 or iv <= 0: return max(0.0, (S - K) if call else (K - S)), (1.0 if S > K else 0.0) if call else (-1.0 if S < K else 0.0)
    d1 = (math.log(S / K) + (r + iv * iv / 2) * T) / (iv * math.sqrt(T)); d2 = d1 - iv * math.sqrt(T)
    return (S * N_(d1) - K * math.exp(-r * T) * N_(d2), N_(d1)) if call else (K * math.exp(-r * T) * N_(-d2) - S * N_(-d1), N_(d1) - 1)


def lot_size(sym, exp):
    try:
        if not _lot["rows"] or time.time() - _lot["t"] > 21600:
            _lot.update(t=time.time(), rows=list(csv.reader(io.StringIO(requests.get("https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv", headers=H, timeout=10).text))))
        rows = _lot["rows"]; hd = [h.strip().upper() for h in rows[0]]; si = hd.index("SYMBOL")
        m = datetime.strptime(exp, "%d-%b-%Y").strftime("%b-%y").upper()
        ci = hd.index(m) if m in hd else next(i for i in range(si + 1, len(hd)) if hd[i])
        for r in rows[1:]:
            if len(r) > ci and r[si].strip().upper() == sym: return int(r[ci].strip())
    except Exception:
        pass
    return None


def fo_rows():
    if _fo["r"] and time.time() - _fo["t"] < 60: return _fo["r"]
    try: r = {x["symbol"]: x for x in nse("equity-stockIndices", index="SECURITIES IN F&O")["data"] if not x.get("priority")}
    except Exception: r = _fo["r"]
    if not r: r = {x: None for x in FO_STATIC}
    _fo.update(t=time.time(), r=r); return r


def agg_news(items):
    now, by = time.time(), {}
    for x in items:
        w = (2 if now - x["ts"] < 7200 else 1 if now - x["ts"] < 43200 else .5) * (1.5 if x["src"] == "NSE Announcements" else 1)
        for st in x["stocks"]:
            b = by.setdefault(st["symbol"], dict(n=0, net=0, off=False, heads=[]))
            b["n"] += 1; b["net"] += (1 if x["score"] > 0 else -1 if x["score"] < 0 else 0) * w; b["off"] = b["off"] or x["src"] == "NSE Announcements"
            if len(b["heads"]) < 4: b["heads"].append(dict(title=x["title"], link=x["link"], sentiment=x["sentiment"], src=x["src"], ago=x["ago"]))
    return by


def nifty_pc():
    try: return next(x["percentChange"] for x in nse("allIndices")["data"] if x["index"] == "NIFTY 50")
    except Exception: return 0


def nverdict(t, b, conf, am, sh):
    strong = abs(b["net"]) >= 2 and conf and t["A"]
    if not conf: return "AVOID (price not confirming)"
    if t["B"] and strong:
        if t["trig"] and t["trig"]["late"]: return "LATE (wait pullback)"
        if not all(g[1] for g in t["gate"]): return "BLOCKED BY RISK GATE"
        if am and not b["off"]: return "WAIT FOR TRIGGER"
        return "SHORT NOW" if sh else "BUY NOW"
    return "WAIT FOR TRIGGER" if (strong or t["A"]) else "AVOID"


@app.route("/api/fonews")
def api_fonews():
    if _cache.get("fo") and time.time() - _cache["fo"][0] < 25: return jsonify(_cache["fo"][1])
    nd, fo = news_payload(), fo_rows(); by = agg_news(nd["items"]); nf = nifty_pc(); stocks = []
    cands = sorted([(k, b) for k, b in by.items() if abs(b["net"]) >= 1 and k in fo], key=lambda kb: -abs(kb[1]["net"]))[:5]
    with ThreadPoolExecutor(5) as ex: rws = list(ex.map(lambda kb: row_for(kb[0], fo), cands))
    for (k, b), r in zip(cands, rws):
        sh = b["net"] < 0
        conf = ((r["pChange"] < 0) if sh else (r["pChange"] > 0)) if r else None; am = (nf < -0.3 and not sh) or (nf > 0.3 and sh)
        stocks.append(dict(symbol=k, ltp=r and r["lastPrice"], pchange=r and r["pChange"], net=round(b["net"], 1), n=b["n"], official=b["off"], direction="PUT" if sh else "CALL",
                           confirm=conf, against_mkt=am, stars=int(1 + (abs(b["net"]) >= 2) + b["off"] + bool(conf) + (not am)), head=b["heads"][0]))
    items = [dict(x, fo=[s["symbol"] for s in x["stocks"] if s["symbol"] in fo]) for x in nd["items"]]
    d = dict(stocks=stocks, items=[x for x in items if x["fo"]][:60], fo_ok=any(fo.values()), nifty=nf, checked=nd["checked"])
    _cache["fo"] = (time.time(), d)
    return jsonify(d)


@app.route("/api/foplan")
def api_foplan():
    sym = re.sub(r"[^A-Z0-9&\-]", "", request.args.get("symbol", "").upper())
    try: cap, rk = float(request.args.get("capital", 100000)), float(request.args.get("risk", 1))
    except ValueError: return jsonify(error="Chukicha input")
    key = ("fp", sym, cap, rk, request.args.get("lot"))
    if _cache.get(key) and time.time() - _cache[key][0] < 20: return jsonify(_cache[key][1])
    fo = fo_rows(); row = row_for(sym, fo); lot_in = request.args.get("lot", type=int)
    if not row: return jsonify(error=f"{sym}: F&O list madhe nahi kinva price data nahi milala.")
    b = agg_news(news_payload()["items"]).get(sym) or dict(n=0, net=0, off=False, heads=[])
    nf = nifty_pc(); sh = b["net"] < 0 if b["net"] else row["pChange"] < 0
    try: t = analyse(row, "F&O NEWS", nf, sh, cap, rk)
    except Exception as e: return jsonify(error="Analysis fail: " + str(e)[:100])
    conf = row["pChange"] < 0 if sh else row["pChange"] > 0; am = (nf < -0.3 and not sh) or (nf > 0.3 and sh)
    v = nverdict(t, b, conf, am, sh); now_ = v.endswith("NOW")
    action = ("BUY PUT NOW" if sh else "BUY CALL NOW") if now_ else ("WAIT: buy " + ("PUT" if sh else "CALL") + f" on {'break below' if sh else 'break above'} ₹{t['entry']}") if v.startswith("WAIT") else v
    out = dict(symbol=sym, name=t["name"], direction="PUT" if sh else "CALL", verdict=v, action=action, ltp=row["lastPrice"], pchange=row["pChange"], net=round(b["net"], 1), confirm=conf, against_mkt=am,
               spot=dict(entry=t["entry"], sl=t["sl"], targets=t["targets"]), heads=b["heads"][:4], pcr=t["op"] and t["op"]["pcr"], maxpain=t["op"] and t["op"]["maxpain"], opt=None, checked=datetime.now(timezone(timedelta(hours=5.5))).strftime("%d %b %Y %H:%M:%S IST"))
    try:
        rc = nse("option-chain-equities", symbol=sym)["records"]; spot = rc.get("underlyingValue") or row["lastPrice"]; ist_ = timezone(timedelta(hours=5.5)); nw = datetime.now(ist_)
        dte = lambda e: (datetime.strptime(e, "%d-%b-%Y").date() - nw.date()).days
        exp = next((e for e in rc["expiryDates"] if dte(e) >= 2), rc["expiryDates"][0])
        rows = sorted([d_ for d_ in rc["data"] if d_["expiryDate"] == exp], key=lambda d_: d_["strikePrice"]); ks = [d_["strikePrice"] for d_ in rows]
        ai = min(range(len(ks)), key=lambda i: abs(ks[i] - spot)); call = not sh; ty = "CE" if call else "PE"; leg = rows[ai].get(ty) or {}
        prem = leg.get("lastPrice") or ((leg.get("bidprice", 0) + leg.get("askPrice", 0)) / 2); iv = (leg.get("impliedVolatility") or 0) / 100
        T = max((datetime.strptime(exp, "%d-%b-%Y").replace(hour=15, minute=30, tzinfo=ist_) - nw).total_seconds(), 3600) / (365 * 86400)
        K = ks[ai]; p0, dl = bs(spot, K, T, iv or 0.3, call)
        lp = lambda x: round(max(0.05, prem + bs(x, K, T * 0.995, iv or 0.3, call)[0] - p0), 2)
        ep, sp, tp = lp(t["entry"]), lp(t["sl"]), [lp(x) for x in t["targets"]]; lot = lot_in or lot_size(sym, exp); ru = max(ep - sp, 0.05)
        lots = int(cap * rk / 100 / (lot * ru)) if lot else None; bid, ask = leg.get("bidprice") or 0, leg.get("askPrice") or 0
        out["opt"] = dict(type=ty, strike=K, expiry=exp, dte=dte(exp), lot=lot, ltp=round(prem, 2), iv=round(iv * 100, 1), delta=round(dl, 2), entry=ep, sl=sp, targets=tp, gain=[round((x - ep) / ep * 100) for x in tp], loss=round((sp - ep) / ep * 100),
                          lots=lots, allow=round(cap * rk / 100), cost=round(ep * lot * max(lots or 1, 1)) if lot else None, maxloss=round(ru * lot * (lots or 1)) if lot else None, spread=round((ask - bid) / ask * 100, 1) if ask and bid else None,
                          oi=leg.get("openInterest"), vol=leg.get("totalTradedVolume"), theta_warn=dte(exp) <= 3,
                          chain=[dict(k=ks[i], ce=(rows[i].get("CE") or {}).get("lastPrice"), pe=(rows[i].get("PE") or {}).get("lastPrice"), coi=(rows[i].get("CE") or {}).get("openInterest"), poi=(rows[i].get("PE") or {}).get("openInterest"), atm=i == ai) for i in range(max(0, ai - 2), min(len(ks), ai + 3))])
    except Exception as e:
        out["opt_error"] = "NSE option chain nahi milali (" + str(e)[:60] + ")"
    out["source"] = "NSE live (option chain)" if out["opt"] else "Yahoo price + model premium (NSE n/a)"
    if not out["opt"]:
        try: out["opt"] = opt_model(sym, row["lastPrice"], t, sh, cap, rk, lot_in)
        except Exception as e: out["opt_error"] += " | model fail: " + str(e)[:60]
    elif lot_in and not out["opt"]["lot"]: out["opt"]["lot"] = lot_in
    out["orb"] = dict(status=t["orb_status"], orh=t["orh"], orl=t["orl"], mid=t["mid"]); out["vwap"] = t["vwap"]; out["market_open"] = ist()[2]
    if not out["market_open"] and not v.startswith("AVOID"): out["action"] = f"MARKET BAND: next session {'PUT' if sh else 'CALL'} plan (reference levels)"
    _cache[key] = (time.time(), out)
    return jsonify(out)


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
<title>Intraday Stock Selection Dashboard</title><style>
:root{color-scheme:light;--nv:#0f172a;--mu:#64748b;--bd:#e2e8f0;--bl:#2563eb;--g:#16a34a;--r:#dc2626;--y:#d97706}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--nv);font:14px/1.5 Roboto,system-ui,sans-serif;padding:24px 16px;max-width:960px;margin:auto}

main{position:relative;z-index:1}h1{font-size:24px;margin:0}.sub{color:var(--mu);margin:2px 0 14px}
h2{font-size:18px;border-left:5px solid var(--bl);padding-left:10px;margin:28px 0 12px}
.box{border:1px solid var(--bd);border-radius:8px;padding:14px;background:#fff}.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.reg{border:1px solid var(--bd);border-top:4px solid var(--bd);border-radius:8px;padding:14px;opacity:.55}.reg.on{opacity:1;box-shadow:0 2px 10px rgba(0,0,0,.08)}
.reg.bu.on{border-top-color:var(--g)}.reg.be.on{border-top-color:var(--r)}.reg b{display:block;margin-bottom:4px}
.tag{font-size:11px;font-weight:700;color:#fff;border-radius:99px;padding:2px 8px;margin-left:6px}
table{width:100%;border-collapse:collapse;border:1px solid var(--bd);font-size:13px}th{background:#f1f5f9;text-align:left;padding:8px;color:var(--mu);font-size:12px}
td{padding:8px;border-top:1px solid var(--bd)}.tw{overflow-x:auto}
.g{color:var(--g)}.r{color:var(--r)}.y{color:var(--y)}.mu{color:var(--mu)}
.lv{display:grid;grid-template-columns:repeat(auto-fit,minmax(105px,1fr));gap:8px;margin:10px 0}.lv div{border:1px solid var(--bd);border-radius:8px;padding:8px;font-size:12px;color:var(--mu)}.lv b{display:block;font-size:16px;color:var(--nv)}
.ck{display:grid;grid-template-columns:1fr 1fr;gap:10px}.ck div{border:1px solid var(--bd);border-radius:8px;padding:10px;font-size:13px}
.ck span{display:inline-block;width:22px;height:22px;border-radius:50%;color:#fff;text-align:center;line-height:22px;font-weight:700;margin-right:6px}
.gd{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;text-align:center}.gd div{border:1px solid var(--bd);border-top:4px solid var(--bl);border-radius:8px;padding:12px;font-size:12px;color:var(--mu)}.gd b{display:block;font-size:20px;color:var(--nv)}
.pill{padding:3px 10px;border-radius:99px;font-weight:700;color:#fff;font-size:12px}a{color:var(--bl)}li{margin:2px 0}
input{width:110px;padding:6px;border:1px solid var(--bd);border-radius:6px}button{padding:7px 14px;border:0;border-radius:6px;background:var(--bl);color:#fff;cursor:pointer}
.ft{margin-top:30px;border-top:1px solid var(--bd);padding-top:10px;color:var(--mu);font-size:12px}
html{scroll-behavior:smooth;scroll-padding-top:60px}nav{position:sticky;top:0;z-index:5;display:flex;gap:16px;align-items:center;background:#fff;border-bottom:1px solid var(--bd);padding:10px 0;overflow-x:auto;white-space:nowrap;font-size:13px}
nav a{color:var(--nv);text-decoration:none;font-weight:500}nav a:hover{color:var(--bl)}.brand{color:var(--bl);font-size:16px}#clk{margin-left:auto;color:var(--mu);font-size:12px}
.pg{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px}.big{font-size:26px;font-weight:700;margin:4px 0}
.tab{display:none}.tab.on{display:block}nav a.act{color:var(--bl);border-bottom:2px solid var(--bl)}.box{box-shadow:0 1px 3px rgba(15,23,42,.06)}
.chip{display:inline-block;border:1px solid var(--bd);border-radius:99px;padding:2px 9px;margin:2px 3px 2px 0;font-size:12px}.sm{font-size:11px!important;padding:1px 7px!important}
@keyframes fadeUp{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}@keyframes flash{0%{background:#dbeafe}100%{background:transparent}}@keyframes mq{from{transform:translateX(0)}to{transform:translateX(-50%)}}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(22,163,74,.6)}70%{box-shadow:0 0 0 7px rgba(22,163,74,0)}100%{box-shadow:0 0 0 0 rgba(22,163,74,0)}}@keyframes shimmer{from{background-position:200% 0}to{background-position:-200% 0}}@keyframes bar{from{width:0}to{width:100%}}
.cal{display:grid;grid-template-columns:repeat(7,1fr);gap:4px}.cd{border-radius:8px;min-height:62px;padding:4px 6px;font-size:12px;display:flex;flex-direction:column;justify-content:space-between}.cd b{font-size:13px}.cd small{color:#334155;font-size:10px}.kg{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:10px 0}.kpi{border:1px solid var(--bd);border-radius:12px;padding:12px 14px;background:#fff;box-shadow:0 1px 3px rgba(15,23,42,.05)}.kl{font-size:12px;color:var(--mu)}.kv{font-size:22px;font-weight:700;margin:2px 0}.ks{font-size:11px;color:var(--mu)}
.panel{border:1px solid var(--bd);border-radius:14px;padding:14px;background:#fff;margin:12px 0;box-shadow:0 1px 3px rgba(15,23,42,.05)}.fg{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}.fg label{font-size:12px;color:var(--mu);display:flex;flex-direction:column;gap:4px}.fg input,.fg select{width:100%;padding:8px;border:1px solid var(--bd);border-radius:8px;background:#fff}
.btn{padding:10px 20px;font-size:14px;font-weight:600;border-radius:10px;background:linear-gradient(135deg,#2563eb,#1d4ed8)}.fchip.act{background:var(--bl);color:#fff;border-color:var(--bl)}.tab.on{animation:fadeUp .35s ease}.box{transition:transform .2s,box-shadow .2s}.box:hover{transform:translateY(-2px);box-shadow:0 6px 16px rgba(15,23,42,.1)}button{transition:filter .15s,transform .1s}button:hover{filter:brightness(1.1)}button:active{transform:scale(.97)}
.live{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:700;color:var(--g);vertical-align:middle}.live i{width:8px;height:8px;border-radius:50%;background:var(--g);animation:pulse 1.6s infinite}
.sk{height:44px;border-radius:8px;margin:6px 0;background:linear-gradient(90deg,#f1f5f9 25%,#e2e8f0 37%,#f1f5f9 63%);background-size:400% 100%;animation:shimmer 1.4s infinite}
#tick{overflow:hidden;border-bottom:1px solid var(--bd);background:#f8fafc;white-space:nowrap}#tk{display:inline-block;animation:mq 60s linear infinite;padding:6px 0}#tick:hover #tk{animation-play-state:paused}.ti{margin-right:34px;font-size:12px}.ti i{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:6px}
.nr{animation:fadeUp .4s both}.nr.new td{animation:flash 3s ease}.bar{height:3px;background:var(--bd);border-radius:3px;overflow:hidden;margin:8px 0}.bar i{display:block;height:100%;background:var(--bl);width:0}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media(max-width:640px){.two,.ck,.gd{grid-template-columns:1fr}}</style></head><body><main>
<nav><b class="brand">Intraday Pulse</b><a href="#" data-t="pulse" onclick="showTab('pulse');return false">Pulse &amp; Index</a><a href="#" data-t="sg" onclick="showTab('sg');return false">Trade Singhal</a><a href="#" data-t="fo" onclick="showTab('fo');return false">F&amp;O News</a><a href="#" data-t="scan" onclick="showTab('scan');return false">Stock Scanner</a><a href="#" data-t="news" onclick="showTab('news');return false">News</a><a href="#" data-t="comm" onclick="showTab('comm');return false">Commodities</a><a href="#" data-t="bt" onclick="showTab('bt');return false">Backtest</a><span id="clk"></span></nav><div id="tick"><div id="tk"><span class="ti mu">Live headlines load hot ahet…</span></div></div><h1 style="margin-top:16px">Intraday Stock Selection Dashboard</h1><div class="sub">Official NSE Sectoral Heatmap &amp; Relative Weakness Method · live data</div>
<div class="box">Capital ₹ <input id="cap" type="number" value="10000"> &nbsp;Risk % <input id="rk" type="number" step="0.1" value="1"> &nbsp;<button onclick="load()">Refresh</button> &nbsp;<span id="st" class="mu"></span></div>
<div class="tab t-pulse on"><h2 id="s-pulse">Market Pulse <span id="pust" class="mu" style="font-size:12px"></span></h2><div id="pu" class="pg"><div class="box sk" style="height:130px"></div><div class="box sk" style="height:130px"></div><div class="box sk" style="height:130px"></div></div>
<h2 id="s-index">Index Entry Planner: Nifty 50 · Sensex · Bank Nifty <span id="ixst" class="mu" style="font-size:12px"></span></h2>
<p class="mu">Opening range 09:15-09:30. Entry = first <b>closed</b> 5-min bar beyond the range (a wick is not a trigger). Stop = range midpoint. <span id="ixc"></span></p>
<div id="ix" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:12px"></div>
<details class="box" style="margin-top:12px"><summary><b>Rules used (PDF + day-trader-skill, MIT)</b></summary><ul>
<li><b>Entry timer:</b> only closed 5-min bars count; no entries before 09:30 or after 14:30 IST; late trigger (&gt;10 min old) = a different trade, wait for pullback.</li>
<li><b>Exit planner:</b> stop and targets are set before entry; stop = opening-range midpoint; targets 1.5R / 2R / 3R. Never move the stop further away.</li>
<li><b>Risk gate:</b> stop on the right side, loss ≤ your risk %, reward:risk ≥ 1:2, within cash, inside the entry window. Max 2 trades a day: take only the top 2.</li>
<li><b>Scanner setups:</b> 20-day closing-high breakout / closing-low breakdown, reclaimed or lost 20-DMA.</li>
<li>US-only parts (SEC filings, Congress trades, Alpaca broker) are not used. This app never places orders.</li></ul></details>
<h2 id="s-breadth">Market Breadth: Advances &amp; Declines <span class="live"><i></i>LIVE</span> <span id="brst" class="mu" style="font-size:12px"></span></h2>
<p class="mu">NSE index breadth, refreshed every 1 min. Shows now vs the previous reading and the change. <span id="brc"></span></p><div class="mu" style="margin:6px 0">Chart index: <select id="brsel" onchange="BSEL=this.value;loadBr()"><option>NIFTY TOTAL MARKET</option><option>NIFTY 500</option><option>NIFTY 50</option><option>NIFTY BANK</option><option>NIFTY MIDCAP 100</option><option>NIFTY SMALLCAP 100</option></select></div><div id="br"></div>
</div><div class="tab t-news"><h2 id="s-news">Live Market News · NSE, Moneycontrol, ET, Mint, BS <span class="live"><i></i>LIVE</span> <span id="nwst" class="mu" style="font-size:12px"></span></h2>
<div class="box"><button onclick="NF='all';drawNews()">All</button> <button onclick="NF='pos';drawNews()" style="background:var(--g)">Positive</button> <button onclick="NF='neg';drawNews()" style="background:var(--r)">Negative</button>
 &nbsp;<label><input type="checkbox" id="onlyst" checked style="width:auto" onchange="drawNews()"> only stock news</label> &nbsp;<span id="nwc" class="mu"></span><div class="bar"><i id="nwbar"></i></div><div id="nwsrc" style="margin-top:8px"></div><div id="nwsum" style="margin:8px 0"></div><div id="nw" class="tw"><div class="sk"></div><div class="sk"></div><div class="sk"></div></div></div>
</div><div class="tab t-scan"><h2 id="s-nt">News-driven Trade Plans <span class="live"><i></i>LIVE</span> <span id="ntst" class="mu" style="font-size:12px"></span></h2>
<p class="mu">Jya stock chi fresh Positive/Negative news ali ani price tya dishene hallay, tyacha trade plan. Source: NSE announcements (sarvat fast) + news feeds. Next check <span id="ntc"></span></p>
<div id="nt"><div class="sk"></div><div class="sk"></div></div><div id="out"></div></div>
<div class="tab t-sg"><h2 id="s-sg">Trade Singhal · NIFTY 5-STAR Buy/Sell Indicator <span class="live"><i></i>LIVE</span> <span id="sgst" class="mu" style="font-size:12px"></span></h2>
<div class="box">Index <select id="sgsym" onchange="loadSG()"><option>NIFTY</option><option>BANKNIFTY</option></select> Supertrend ATR <input id="sgatr" type="number" value="10" style="width:60px"> × <input id="sgmul" type="number" step="0.5" value="3" style="width:60px"> Volume × avg <input id="sgvol" type="number" step="0.1" value="1" style="width:60px"> <button onclick="loadSG()">Refresh</button> <span id="sgc" class="mu"></span>
<details open><summary><b>Plan / rules</b></summary><ul>
<li><b>Strong BUY:</b> price &gt; EMA 21, VWAP, VWMA 20 and Supertrend, and 3-min volume above threshold. <b>Strong SELL:</b> price below all four, volume above threshold.</li>
<li><b>Time filter:</b> signals only 09:31 AM - 03:00 PM. <b>One signal per day</b> (BUY or SELL, then no more that day).</li>
<li><b>Stop Loss</b> = Supertrend line (yellow). <b>Target</b> = Entry ± Risk (orange), Risk = |Entry − Supertrend|, so <b>R:R = 1:1</b>.</li>
<li>Best on NIFTY / BANKNIFTY, 3 to 15-minute charts, intraday momentum continuation.</li></ul></details></div>
<div id="sg"><div class="sk"></div><div class="sk"></div></div></div>
<div class="tab t-fo"><h2 id="s-fo">Stock Options · News-driven Call / Put <span class="live"><i></i>LIVE</span> <span id="fost" class="mu" style="font-size:12px"></span></h2>
<p class="mu">Zee Business, CNBC-TV18 / Awaaz, Moneycontrol, INDmoney, ET, Mint, NSE announcements chya news madhun <b>F&amp;O stocks</b>. Stock var click kara = Call/Put trade plan (strike, premium entry, SL, T1-T3, lots). Next check <span id="foc"></span></p>
<div class="mu" style="margin:6px 0">Lot size (auto nahi milala tar broker madhun tak): <input id="folot" type="number" style="width:80px" onchange="loadFOPlan()"></div><div id="fo"><div class="sk"></div><div class="sk"></div><div class="sk"></div></div><div id="fopl" style="margin-top:14px"></div></div>
<div class="tab t-comm"><h2 id="s-comm">Commodities: Gold, Silver &amp; Crude Oil <span id="cmst" class="mu" style="font-size:12px"></span></h2>
<p class="mu">International futures (USD), news refresh every 2 min · <span id="cmc"></span></p><div id="cm" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:12px"></div>
<p class="mu">Direction = short-term lean from 5-min trend, VWAP, previous close and news. It is not a guaranteed prediction. MCX (INR) price follows these but also depends on USD/INR and duty.</p>
</div><div class="tab t-bt"><h2 id="s-bt">Backtest: ORB method on past data <span id="btst" class="mu" style="font-size:12px"></span></h2>
<div class="panel"><div class="row" style="justify-content:space-between"><div><b style="font-size:17px">ORB Breakout · Options Buying</b><div class="mu">15-min opening range · first closed 5-min bar beyond it = entry · SL = range midpoint · 50% at 1.5R then SL to entry · rest at 3R · exit 15:15</div></div><button class="btn" onclick="runBT()">▶ Run backtest</button></div>
<div class="fg"><label>Symbols<input id="btsym" value="NIFTY,SENSEX,BANKNIFTY"></label><label>Side<select id="btside"><option value="both">Both (Call + Put)</option><option value="buy">Call only</option><option value="short">Put only</option></select></label>
<label>Capital mode<select id="btcm"><option value="off" selected>Off (every signal, 1 lot) · 7-8 trades/day</option><option value="daily">Daily reset (roj ₹ capital)</option><option value="strict">Strict (compounding)</option></select></label>
<label>Max trades / day<input id="btmd" value="8"></label><label>Re-entries / symbol<input id="btre" value="6"></label><label>Fresh breakout<select id="btfr"><option value="0" selected>OFF (more trades)</option><option value="1">ON (strict)</option></select></label>
<label>Spot cost %<input id="btcost" type="number" step="0.01" value="0.05"></label><label>IV % (optional)<input id="btiv" placeholder="auto"></label><label>Lot (optional)<input id="btlot" placeholder="auto"></label><label>Option cost ₹/lot<input id="btoc" value="60"></label></div>
<details><summary class="mu">Notes</summary><p class="mu">Default (Off + Fresh breakout OFF) = roj 7-8 trades dakhvto, pan <b>₹10k madhe ekach veli ek lot basto</b>, mhanun he real cash simulation nahi. Real capital check pahije tar "Daily reset" kinva "Strict" nivda. Capital: top madhe "Capital" ani "Risk %". Daily reset = roj navin capital (nuksan pudhchya divasa var jat nahi). Off = capital check nahi, pratyek signal 1 lot. Stop SL ani target ekach bar madhe asel tar SL adhi dharla ahe. Free data fakt ~60 divasancha, mhanun sample lahan ahe. Past results bhavishya sangat nahit.</p></details>
<div id="bt"></div></div>
</div><div class="tab t-scan"><div id="hist"></div><h2>Stage 4: Trade Execution, Sizing &amp; Risk Guardrails</h2>
<div class="gd"><div>RISK PER TRADE<b>Max 1% - 1.5%</b>Calculate position size before the order.</div><div>MAX DAILY TRADES<b>2 High Quality</b>Stop terminal after 2 trades.</div><div>RISK TO REWARD<b>Min 1:2 Target</b>Book 50% at 1:1.5 and trail SL to entry.</div></div>
<h2>Daily Action Checklist</h2><div class="box"><p>☐ <b>09:15 - 09:20</b> Open dashboard, check Market Bias.</p><p>☐ <b>09:20 - 09:25</b> If Bearish, pick the most red sector. If Bullish, the most green.</p><p>☐ <b>09:25 - 09:30</b> Filter top 2-3 stocks with strong volume.</p><p>☐ <b>09:30 - 10:30</b> Wait for ORB breakout or VWAP pull-back rejection. Execute with strict Stop Loss.</p><p>☐ <b>Rule of Survival:</b> If setup does not match on your terminal, <b>TAKE NO TRADE</b>. Capital preservation is priority #1.</p></div>
</div><div class="ft">Educational tool, not SEBI-registered advice. Signals are rule-based, no guarantee of profit. NSE data is unofficial and may be delayed or blocked.</div>
<script>
const istDay=()=>new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Kolkata'});
const $=s=>document.querySelector(s),cl=v=>v>=0?'g':'r',col=v=>/^(BUY|SHORT)/.test(v)?'var(--g)':/^(WAIT|LATE)/.test(v)?'var(--y)':'var(--r)';
const stt=p=>p<=-2?'Severe Breakdown':p<=-1?'Moderate Weakness':p<-.2?'Mild Selling':p<.2?'Defensive / Flat':p<1?'Mild Strength':'Outperforming (Green)';
async function load(){$('#st').textContent='Loading…';
 try{const d=await(await fetch(`/api/scan?capital=${$('#cap').value}&risk=${$('#rk').value}`)).json();
  if(d.error){$('#st').textContent='Error: '+d.error;return}
  $('#st').textContent=(d.market_open?'🟢 Market open':'🔴 Market closed (last session data)')+' · '+d.time;render(d);hist(d)}catch(e){$('#st').textContent='Error: '+e}}
const op=(n,o)=>o?`<b>${n}</b>: PCR <b>${o.pcr}</b> · Max Pain ${o.maxpain} · Support (max Put OI) <b class="g">${o.support}</b> · Resistance (max Call OI) <b class="r">${o.resistance}</b> · ${o.label}<br>`:`<b>${n}</b>: option data n/a<br>`;
function extra(d){let h=`<div class="box" style="margin:10px 0">${op('NIFTY',d.nifty_opt)}${op('BANKNIFTY',d.bank_opt)}</div><h2>Movers beyond ±2% &amp; Moneycontrol News</h2>`;
 if(!d.movers.length)return h+'<p class="mu">No stock moved more than 2% in the market direction.</p>';
 return h+d.movers.map(x=>`<div class="box" style="margin-bottom:10px"><b>${x.symbol}</b> <span class="mu">${x.name}</span> <b class="${cl(x.pchange)}">${x.pchange}%</b> · Vol ${(x.volume||0).toLocaleString('en-IN')} · news score <b class="${cl(x.score)}">${x.score}</b><ul>${x.news.map(n=>`<li><span class="pill sm" style="background:${SC[n.sentiment]}">${n.sentiment}</span> <a href="${n.link}" target="_blank" rel="noopener">${n.title}</a> <span class="mu">${n.src} · ${n.ago}</span></li>`).join('')||'<li class="mu">No recent news found</li>'}</ul></div>`).join('')}
function hist(d){try{const day=istDay();
 localStorage.setItem('scan_'+day,JSON.stringify({t:d.time,bias:d.bias,n:d.nifty,b:d.banknifty,tr:d.trades.map(t=>({s:t.symbol,sd:t.side,v:t.verdict,e:t.entry,sl:t.sl,t1:t.targets[0],t2:t.targets[1],t3:t.targets[2]}))}));
 const ks=Object.keys(localStorage).filter(k=>k.startsWith('scan_')).sort().reverse().slice(0,15);
 $('#hist').innerHTML='<h2>Past Scans (old data)</h2><div class="tw"><table><tr><th>Date</th><th>Bias</th><th>Nifty</th><th>BankNifty</th><th>Trade ideas</th></tr>'+ks.map(k=>{const x=JSON.parse(localStorage[k]);return `<tr><td>${k.slice(5)}<br><span class="mu">${x.t}</span></td><td>${x.bias}</td><td class="${cl(x.n)}">${x.n}%</td><td class="${cl(x.b)}">${x.b}%</td><td>${x.tr.map(y=>`${y.s} ${y.sd} @${y.e} SL ${y.sl} T ${y.t1}/${y.t2}/${y.t3} (${y.v})`).join('<br>')||'No trade'}</td></tr>`}).join('')+'</table></div>'}catch(e){}}
let NW=[],drawn=new Set(),NF='all',seenT=new Set(),newSet=new Set(),first=true,nxt=0;
async function loadNews(){try{const d=await(await fetch('/api/news')).json();
 d.items.forEach(x=>{if(!first&&!seenT.has(x.title))newSet.add(x.title);seenT.add(x.title)});first=false;NW=d.items;$('#nwsrc').innerHTML='<span class="mu">Sources (fresh, last 36 h):</span> '+d.sources.map(s=>`<span class="chip" style="border-color:${s.err?'var(--r)':s.n?'var(--g)':'var(--bd)'}">${s.err?'✘':s.n?'●':'○'} ${s.name} ${s.n}</span>`).join(' ');
 $('#nwst').textContent='· last checked '+d.checked;nxt=Date.now()+60000;tickNews();drawNews()}catch(e){$('#nwst').textContent='· news error'}}
function tickNews(){const b=$('#nwbar');if(b){b.style.animation='none';void b.offsetWidth;b.style.animation='bar 60s linear'}
 const L=NW.slice(0,16),h=L.map(x=>`<span class="ti"><i style="background:${SC[x.sentiment]}"></i>${x.stocks[0]?'<b>'+x.stocks[0].symbol+'</b> ':''}${x.title}</span>`).join('');
 $('#tk').innerHTML=h+h;$('#tk').style.animationDuration=Math.max(30,L.reduce((a,x)=>a+x.title.length,0)*.16)+'s'}
function drawNews(){const o=$('#onlyst').checked,sc=SC;
 const cnt={Positive:0,Negative:0,Neutral:0},by={};NW.forEach(x=>{cnt[x.sentiment]++;x.stocks.forEach(s=>{const b=by[s.symbol]=by[s.symbol]||{n:0,sc:0};b.n++;b.sc+=x.score})});
 $('#nwsum').innerHTML=`<b>Sentiment mix (${NW.length} news):</b> <span class="g">Positive ${cnt.Positive}</span> · <span class="r">Negative ${cnt.Negative}</span> · Neutral ${cnt.Neutral}<br>`+Object.entries(by).sort((a,b)=>b[1].n-a[1].n).slice(0,14).map(([k,b])=>`<span class="chip" style="border-color:${b.sc>0?'var(--g)':b.sc<0?'var(--r)':'var(--bd)'}"><b>${k}</b> ${b.n} · ${b.sc>0?'Positive':b.sc<0?'Negative':'Neutral'}</span>`).join(' ');
 const L=NW.filter(x=>(!o||x.stocks.length)&&(NF=='all'||(NF=='pos'?x.score>0:x.score<0)));
 $('#nw').innerHTML=L.length?'<table><tr><th>Time</th><th>Stock</th><th>Sentiment</th><th>Headline</th></tr>'+L.map(x=>`<tr class="nr ${newSet.has(x.title)?'new':''}" ${drawn.has(x.title)?'style="animation:none"':''}><td class="mu">${x.time}<br>${x.ago}</td><td>${x.stocks.map(s=>`<b>${s.symbol}</b>${s.pc==null?'':` <span class="${cl(s.pc)}">${s.pc}%</span>`}`).join('<br>')||'<span class="mu">-</span>'}</td><td><span class="pill" style="background:${sc[x.sentiment]}">${x.sentiment}</span></td><td>${newSet.has(x.title)?'<span class="pill" style="background:var(--bl)">NEW</span> ':''}<a href="${x.link}" target="_blank" rel="noopener">${x.title}</a><br><span class="mu">${x.src}</span></td></tr>`).join('')+'</table>':'<span class="mu">Koni fresh news milali nahi. Varche Sources chips baga (✘ = source band).</span>';L.forEach(x=>drawn.add(x.title))}
setInterval(()=>{const s=Math.max(0,Math.round((nxt-Date.now())/1000));$('#nwc').textContent='Next check in '+Math.floor(s/60)+':'+String(s%60).padStart(2,'0')},1000);
loadNews();setInterval(loadNews,60000);
let cnx=0;
async function loadComm(){try{const d=await(await fetch('/api/commodities')).json(),dc={UP:'var(--g)',DOWN:'var(--r)',SIDEWAYS:'var(--y)'},ar={UP:'▲',DOWN:'▼',SIDEWAYS:'◆'};
 $('#cm').innerHTML=d.items.map(x=>`<div class="box"><b style="font-size:16px">${x.name}</b> <span class="pill" style="background:${dc[x.direction]}">${ar[x.direction]} ${x.direction}</span>
 ${x.p?`<div style="font-size:22px;font-weight:700;margin:6px 0">${x.p.price} <span class="mu" style="font-size:12px">${x.unit}</span> <span class="${cl(x.p.chg)}" style="font-size:14px">${x.p.chg}%</span></div>
 <div class="mu">VWAP ${x.p.vwap} · Day Low (support) <b class="g">${x.p.low}</b> · Day High (resistance) <b class="r">${x.p.high}</b></div>`:'<p class="y">Price data n/a (news-only view)</p>'}
 <p class="mu">Score ${x.score>0?'+':''}${x.score}: ${x.why.join(' · ')||'no signals'}</p>
 <ul style="padding-left:16px">${x.news.map(n=>`<li><span class="pill sm" style="background:${SC[sl(n.score)]}">${sl(n.score)}</span> <a href="${n.link}" target="_blank" rel="noopener">${n.title}</a> <span class="mu">${n.src} · ${n.time}</span></li>`).join('')||'<li class="mu">No news</li>'}</ul></div>`).join('');
 $('#cmst').textContent='· last checked '+d.checked;cnx=Date.now()+120000}catch(e){$('#cmst').textContent='· error'}}
setInterval(()=>{const s=Math.max(0,Math.round((cnx-Date.now())/1000));$('#cmc').textContent='Next check in '+Math.floor(s/60)+':'+String(s%60).padStart(2,'0')},1000);
loadComm();setInterval(loadComm,120000);
let ixn=0;
async function loadIdx(){try{const d=await(await fetch('/api/indices')).json();
 $('#ix').innerHTML=d.items.map(x=>{if(x.error)return `<div class="box"><b>${x.name}</b><p class="y">${x.error}</p></div>`;
  const tg=x.trig,pl=(s,lbl,lv)=>{const p=x.plans[s],on=tg&&tg.side==s,c=s=='BUY'?'var(--g)':'var(--r)';return `<div style="border:1px solid ${on?c:'var(--bd)'};border-radius:8px;padding:8px;margin-top:8px"><b style="color:${c}">${lbl} ${lv}</b>${on?` <span class="pill" style="background:${c}">TRIGGERED ${tg.time} @ ${tg.price}${tg.late?' (late)':''}</span>`:''}<br>Entry <b>${p.entry}</b> · SL <b class="r">${p.sl}</b> · T1 <b class="g">${p.t[0]}</b> · T2 <b class="g">${p.t[1]}</b> · T3 <b class="g">${p.t[2]}</b></div>`};
  return `<div class="box"><b style="font-size:16px">${x.name}</b> <span class="pill" style="background:${tg?(tg.side=='BUY'?'var(--g)':'var(--r)'):x.expired?'var(--mu)':'var(--y)'}">${tg?'TRIGGERED '+tg.side:x.expired?'EXPIRED':'WAITING'}</span>
  <div style="font-size:22px;font-weight:700;margin:6px 0">${x.last}</div><div class="mu">OR High <b>${x.orh}</b> · Mid ${x.mid} · Low <b>${x.orl}</b><br>Distance: ${(x.orh-x.last).toFixed(1)} pts to High · ${(x.last-x.orl).toFixed(1)} pts to Low</div>${pl('BUY','Buy above','OR High')}${pl('SHORT','Short below','OR Low')}</div>`}).join('');
 $('#ixst').textContent='· last checked '+d.checked;ixn=Date.now()+60000}catch(e){$('#ixst').textContent='· error'}}
setInterval(()=>{const s=Math.max(0,Math.round((ixn-Date.now())/1000));$('#ixc').textContent='Next check in '+s+'s'},1000);
loadIdx();setInterval(loadIdx,60000);
let BTD=null;const MON=['January','February','March','April','May','June','July','August','September','October','November','December'];
const rup=n=>(n>0?'+':'')+Math.round(n).toLocaleString('en-IN'),pcn=(a,b)=>((a-b)/b*100).toFixed(0);
function optRows(L,total){return `<div class="tw"><table><tr><th>#</th><th>Date</th><th>Trade (what you buy)</th><th>Lots</th><th>Entry premium</th><th>Stop Loss premium</th><th>Target premium</th><th>Exit (time · spot · premium)</th><th>P&amp;L ₹</th></tr>${[...L].reverse().map((t,i)=>{const o=t.opt;return `<tr style="background:${t.pnl_opt>0?'rgba(22,163,74,.07)':'rgba(220,38,38,.07)'}"><td>${total-i}</td><td>${t.date}</td><td><b class="${t.side=='BUY'?'g':'r'}">${o.call}</b><br><span class="mu">${t.side=='BUY'?'CALL':'PUT'} · exp ${o.expiry} · lot ${o.lot}</span></td><td>${t.lots}<br><span class="mu">₹${t.invested.toLocaleString('en-IN')} · SL risk ${t.slrisk}% of capital</span></td><td><b>₹${o.entry_prem}</b><br><span class="mu">${t.time} · spot ${t.entry}</span></td><td class="r"><b>₹${o.sl_prem}</b> (${pcn(o.sl_prem,o.entry_prem)}%)<br><span class="mu">spot ${t.sl}</span></td><td class="g">T1 <b>₹${o.t1_prem}</b> (+${pcn(o.t1_prem,o.entry_prem)}%)<br>T3 <b>₹${o.t3_prem}</b> (+${pcn(o.t3_prem,o.entry_prem)}%)</td><td>${o.exit_legs.map(l=>`<div style="margin-bottom:4px"><b>${l.label}</b> <span class="mu">${l.frac<1?Math.round(l.frac*100)+'% qty':''}</span><br>🕒 <b>${l.time}</b> · spot <b>${l.spot}</b> · premium <b>₹${l.prem}</b></div>`).join('')}<span class="mu">held ${Math.floor(o.held/60)?Math.floor(o.held/60)+'h ':''}${o.held%60}m · avg exit ₹${o.exit_prem}</span></td><td class="${cl(t.pnl_opt)}"><b>₹${rup(t.pnl_opt)}</b><br><span class="mu">${o.pct>0?'+':''}${o.pct}% on premium</span></td></tr>`}).join('')}</table></div>`}
function showDay(ts){const L=BTD.trades.filter(t=>t.ts==ts),x=BTD.days.find(z=>z.ts==ts);$('#btday').innerHTML=`<div class="box" style="margin:10px 0"><b>${x.date}</b>: <b class="${cl(x.pnl)}">₹${rup(x.pnl)}</b> · ${x.n} trades · ${x.wins} win · equity end ₹${x.end.toLocaleString('en-IN')}${optRows(L,L.length)}</div>`}
function calHtml(d){const D={};d.days.forEach(x=>D[x.ts]=x);const mx=Math.max(1,...d.days.map(x=>Math.abs(x.pnl))),f=new Date(d.days[0].ts*864e5),l=new Date(d.days[d.days.length-1].ts*864e5);let y=f.getUTCFullYear(),m=f.getUTCMonth(),out='';
 while(y<l.getUTCFullYear()||(y==l.getUTCFullYear()&&m<=l.getUTCMonth())){const dim=new Date(Date.UTC(y,m+1,0)).getUTCDate(),off=(new Date(Date.UTC(y,m,1)).getUTCDay()+6)%7;let c='<div class="cal">'+['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(n=>`<b class="mu" style="font-size:11px">${n}</b>`).join(''),mp=0,g=0,r=0;
  for(let i=0;i<off;i++)c+='<div></div>';
  for(let dd=1;dd<=dim;dd++){const ts=Math.floor(Date.UTC(y,m,dd)/864e5),x=D[ts],wk=(off+dd-1)%7>4;
   if(x){mp+=x.pnl;if(x.pnl>0)g++;else if(x.pnl<0)r++;c+=`<div class="cd" style="background:rgba(${x.pnl>=0?'22,163,74':'220,38,38'},${(.2+.6*Math.abs(x.pnl)/mx).toFixed(2)});cursor:pointer" onclick="showDay(${ts})"><span>${dd}</span><b>${x.pnl>0?'+':''}${x.pnl.toLocaleString('en-IN')}</b><small>${x.n} trade${x.n>1?'s':''}</small></div>`}
   else c+=`<div class="cd" style="background:${wk?'#f8fafc':'#f1f5f9'}"><span class="mu">${dd}</span></div>`}
  out+=`<h4 style="margin:12px 0 6px">${MON[m]} ${y} <span class="${cl(mp)}">₹${rup(mp)}</span> <span class="mu" style="font-weight:400">${g} green · ${r} red days</span></h4>${c}</div>`;m++;if(m>11){m=0;y++}}
 return out}
const kpi=(l,v,c,s)=>`<div class="kpi"><div class="kl">${l}</div><div class="kv ${c||''}">${v}</div>${s?`<div class="ks">${s}</div>`:''}</div>`;
function eqChart(cap,cur){const C=[cap,...cur.map(v=>v+cap)],n=C.length,W=640,Hh=150,mn=Math.min(...C),mx=Math.max(...C),Y=v=>10+(1-(v-mn)/((mx-mn)||1))*(Hh-20),X=i=>i/(n-1||1)*W;let pk=C[0];const D=C.map(v=>{pk=Math.max(pk,v);return v-pk}),dm=Math.min(...D,-1),col=C[n-1]>=cap?'#16a34a':'#dc2626',P=C.map((v,i)=>`${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(' ');
 return `<svg viewBox="0 0 ${W} ${Hh}" style="width:100%;max-height:170px"><line x1="0" x2="${W}" y1="${Y(cap)}" y2="${Y(cap)}" stroke="#cbd5e1" stroke-dasharray="4"/><polygon points="0,${Y(cap)} ${P} ${W},${Y(cap)}" fill="${col}" fill-opacity=".12"/><polyline fill="none" stroke="${col}" stroke-width="2" points="${P}"/><text x="4" y="12" font-size="11" fill="#64748b">₹${Math.round(mx).toLocaleString('en-IN')}</text><text x="4" y="${Hh-4}" font-size="11" fill="#64748b">₹${Math.round(mn).toLocaleString('en-IN')}</text></svg>
 <svg viewBox="0 0 ${W} 56" style="width:100%;max-height:70px"><polygon points="0,2 ${D.map((v,i)=>`${X(i).toFixed(1)},${(2+v/dm*48).toFixed(1)}`).join(' ')} ${W},2" fill="#dc2626" fill-opacity=".25" stroke="#dc2626"/></svg><div class="mu" style="text-align:center;font-size:11px">Equity (upar) · Drawdown (khali)</div>`}
function histSvg(days){const mxn=Math.max(8,...days.map(x=>x.n)),cnt=Array(mxn+1).fill(0);days.forEach(x=>cnt[x.n]++);const mc=Math.max(1,...cnt),W=320,Hh=110,bw=W/(mxn+1);
 return `<svg viewBox="0 0 ${W} ${Hh+16}" style="width:100%;max-height:150px">${cnt.map((c,i)=>{const h=c/mc*(Hh-18);return `<rect x="${i*bw+2}" y="${Hh-h}" width="${bw-4}" height="${h}" rx="3" fill="${i>=7?'#16a34a':'#93c5fd'}"/><text x="${i*bw+bw/2}" y="${Hh+12}" text-anchor="middle" font-size="10" fill="#64748b">${i}</text><text x="${i*bw+bw/2}" y="${Hh-h-3}" text-anchor="middle" font-size="10">${c||''}</text>`}).join('')}</svg>`}
function dowSvg(days){const nm=['Mon','Tue','Wed','Thu','Fri'],a=[0,0,0,0,0];days.forEach(x=>{const w=(x.ts+3)%7;if(w<5)a[w]+=x.pnl});const m=Math.max(1,...a.map(Math.abs)),W=320,mid=55;
 return `<svg viewBox="0 0 ${W} 120" style="width:100%;max-height:150px"><line x1="0" x2="${W}" y1="${mid}" y2="${mid}" stroke="#cbd5e1"/>${a.map((v,i)=>{const h=Math.abs(v)/m*(mid-16);return `<rect x="${i*62+12}" y="${v>=0?mid-h:mid}" width="40" height="${h}" rx="3" fill="${v>=0?'#16a34a':'#dc2626'}"/><text x="${i*62+32}" y="116" text-anchor="middle" font-size="11" fill="#64748b">${nm[i]}</text><text x="${i*62+32}" y="${v>=0?mid-h-3:mid+h+11}" text-anchor="middle" font-size="10">${Math.round(v)}</text>`}).join('')}</svg>`}
let BTF='all';
function btFilter(f){BTF=f;const L=BTD.trades.filter(t=>f=='all'||(f=='W'&&t.pnl_opt>0)||(f=='L'&&t.pnl_opt<=0)||(f=='CALL'&&t.side=='BUY')||(f=='PUT'&&t.side=='SHORT')||t.symbol==f);$('#btlog').innerHTML=optRows(L,L.length);document.querySelectorAll('.fchip').forEach(e=>e.classList.toggle('act',e.dataset.f==f))}
function optSec(d){const T=d.opt_total;if(!T||!T.n)return `<p class="y">Ya settings madhe ek pan trade nahi milala (skipped: ${d.skipped_n||0}). Capital mode "Off" kinva capital vadhva.</p>`;
 const tr=d.trades,W=tr.filter(t=>t.pnl_opt>0),Ls=tr.filter(t=>t.pnl_opt<=0),sm=a=>a.reduce((s,t)=>s+t.pnl_opt,0),aw=W.length?sm(W)/W.length:0,al=Ls.length?sm(Ls)/Ls.length:0,dd=d.days,bd=dd.reduce((a,x)=>x.pnl>a.pnl?x:a,dd[0]),wd=dd.reduce((a,x)=>x.pnl<a.pnl?x:a,dd[0]),big=dd.filter(x=>x.n>=7).length,td=dd.filter(x=>x.n>0);
 let st=0,ms=0;tr.forEach(t=>{st=t.pnl_opt<=0?st+1:0;ms=Math.max(ms,st)});const ret=((T.final-d.cap)/d.cap*100).toFixed(1),sk=Object.entries(d.skipped).map(([k,v])=>`${k}: ${v}`).join(' · '),as=d.symbols.filter(s=>s.iv).map(s=>`${s.name}: IV ${s.iv}% · lot ${s.lot} · ${s.expiry_rule}`).join(' | '),er=d.symbols.filter(s=>s.error).map(s=>`${s.name}: ${s.error}`).join(' | '),
 chips=['all','W','L','CALL','PUT',...d.symbols.filter(s=>s.n).map(s=>s.name)].map(f=>`<span class="chip fchip ${f=='all'?'act':''}" data-f="${f}" style="cursor:pointer" onclick="btFilter('${f}')">${{all:'All',W:'Winners',L:'Losers',CALL:'CALL',PUT:'PUT'}[f]||f}</span>`).join('');
 return `<div class="mu" style="margin:6px 0">${d.first} to ${d.last} · ${T.days} trading days · capital mode: <b>${{daily:'Daily reset',strict:'Strict (compounding)',off:'Off (every signal, 1 lot)'}[d.mode]}</b> · fresh breakout ${d.fresh?'ON':'OFF'}</div>
 <div class="kg">${kpi('Net P&amp;L','₹'+rup(T.total),cl(T.total),ret+'% on ₹'+d.cap.toLocaleString('en-IN'))}${kpi('Win rate',T.win+'%','',W.length+' win / '+Ls.length+' loss')}${kpi('Trades',T.n,'',(T.n/Math.max(1,td.length)).toFixed(1)+' / day · '+big+' days with 7+')}${kpi('Profit factor',T.pf??'-','','payoff '+(al?Math.abs(aw/al).toFixed(2):'-'))}${kpi('Max drawdown','₹'+T.dd_eq.toLocaleString('en-IN'),'r','losing streak '+ms)}${kpi('Green / Red days',`<span class="g">${T.green}</span> / <span class="r">${T.red}</span>`)}${kpi('Best day','₹'+rup(bd.pnl),'g',bd.date)}${kpi('Worst day','₹'+rup(wd.pnl),'r',wd.date)}${kpi('Avg win / loss',`₹${rup(aw)} / ₹${rup(al)}`)}${kpi('Expectancy / trade','₹'+rup(T.total/T.n),cl(T.total))}</div>
 <p class="mu">${sk?'Skipped: '+sk+'. ':''}${er}</p>
 <div class="two"><div class="panel"><b>Equity curve &amp; drawdown</b>${eqChart(d.cap,d.opt_curve)}</div><div class="panel"><b>Trades per day</b> <span class="mu">(hirva = 7+ trades)</span>${histSvg(dd)}<div class="mu" style="text-align:center;font-size:11px">x = trades in a day · y = days</div></div></div>
 <div class="two"><div class="panel"><b>P&amp;L by weekday (₹)</b>${dowSvg(dd)}</div><div class="panel"><b>Calls vs Puts</b>${['BUY','SHORT'].map(sd=>{const a=tr.filter(t=>t.side==sd),p=a.reduce((s,t)=>s+t.pnl_opt,0),w=a.filter(t=>t.pnl_opt>0).length;return `<p>${sd=='BUY'?'<b class="g">CALL (CE)</b>':'<b class="r">PUT (PE)</b>'}: ${a.length} trades · win ${a.length?Math.round(w/a.length*100):0}% · <b class="${cl(p)}">₹${rup(p)}</b></p>`}).join('')}<p class="mu">Exit reasons: ${Object.entries(tr.reduce((o,t)=>(o[t.why]=(o[t.why]||0)+1,o),{})).map(([k,v])=>k+' '+v).join(' · ')}</p></div></div>
 <div class="panel"><div class="row" style="justify-content:space-between"><b>Trade log</b><span>${chips}</span></div><div id="btlog" style="max-height:520px;overflow-y:auto;margin-top:8px">${optRows(tr,tr.length)}</div></div>
 <div class="panel"><b>Calendar: daily profit / loss</b> <span class="mu" style="font-size:12px">(day var click = tya divasache trades)</span>${calHtml(d)}<div id="btday"></div></div>
 <p class="mu">${as}. Premiums = Black-Scholes estimate (assumed IV), repriced at each exit (theta included). Real premiums differ. Lot size broker madhe verify kara.</p>`}
async function runBT(){$('#btst').textContent='Running… (10-40 sec)';
 try{const d=await(await fetch(`/api/backtest?symbols=${encodeURIComponent($('#btsym').value)}&side=${$('#btside').value}&cost=${$('#btcost').value}&iv=${$('#btiv').value}&lot=${$('#btlot').value}&ocost=${$('#btoc').value||60}&maxday=${$('#btmd').value||8}&reent=${$('#btre').value||6}&cm=${$('#btcm').value}&fresh=${$('#btfr').value}&capital=${$('#cap').value}&risk=${$('#rk').value}`)).json();
  if(d.error){$('#btst').textContent=d.error;return}
  BTD=d;const T=d.total,oc={};d.trades.forEach(t=>oc[t.why]=(oc[t.why]||0)+1);if(!T.n){$('#btst').textContent='No trades found in the data (Yahoo gives ~60 days).';$('#bt').innerHTML='';return}
  $('#btst').textContent=`${d.first} to ${d.last}`;const c=d.curve,mn=Math.min(0,...c),mx=Math.max(0,...c),W=600,Hh=130,y=v=>Hh-8-(v-mn)/((mx-mn)||1)*(Hh-16);
  const pts=c.map((v,i)=>`${(i/Math.max(1,c.length-1))*W},${y(v)}`).join(' ');
  $('#bt').innerHTML=optSec(d)+`<details><summary><b>Underlying (spot) results &amp; trade log</b></summary><div class="lv"><div>Trades<b>${T.n}</b></div><div>Win rate<b>${T.win}%</b></div><div>Avg R / trade<b class="${cl(T.avg)}">${T.avg}</b></div><div>Total R<b class="${cl(T.total)}">${T.total}</b></div><div>P&amp;L (₹, at your risk %)<b class="${cl(T.pnl)}">${T.pnl.toLocaleString('en-IN')}</b></div><div>Profit factor<b>${T.pf??'-'}</b></div><div>Max drawdown<b class="r">${T.dd}R (₹${T.ddr.toLocaleString('en-IN')})</b></div></div>
  <svg viewBox="0 0 ${W} ${Hh}" style="width:100%;max-height:150px"><line x1="0" x2="${W}" y1="${y(0)}" y2="${y(0)}" stroke="#cbd5e1" stroke-dasharray="4"/><polyline fill="none" stroke="${c[c.length-1]>=0?'#16a34a':'#dc2626'}" stroke-width="2" points="${pts}"/></svg><div class="mu" style="text-align:center">Equity curve (₹), all trades in date order</div>
  <div class="tw"><table><tr><th>Symbol</th><th>Days</th><th>Trades</th><th>Win %</th><th>Avg R</th><th>Total R</th><th>P&amp;L ₹</th><th>Max DD R</th></tr>${d.symbols.map(s=>s.error?`<tr><td>${s.name}</td><td colspan="7" class="r">${s.error}</td></tr>`:`<tr><td><b>${s.name}</b></td><td>${s.days}</td><td>${s.n}</td><td>${s.win??'-'}</td><td class="${cl(s.avg||0)}">${s.avg??'-'}</td><td class="${cl(s.total||0)}">${s.total??'-'}</td><td class="${cl(s.pnl||0)}">${(s.pnl||0).toLocaleString('en-IN')}</td><td>${s.dd??'-'}</td></tr>`).join('')}</table></div>
  <details open><summary><b>Trade log (${d.trades.length} trades, newest first)</b></summary><p class="mu">Outcomes: ${Object.entries(oc).map(([k,v])=>`${k}: <b>${v}</b>`).join(' · ')}</p>
  <div class="tw"><table><tr><th>#</th><th>Date</th><th>Symbol</th><th>Call</th><th>Entry (why)</th><th>SL</th><th>T1 (1.5R)</th><th>T3 (3R)</th><th>Exit</th><th>Points</th><th>Qty</th><th>P&amp;L ₹</th><th>R</th></tr>${[...d.trades].reverse().map((t,i)=>`<tr style="background:${t.pnl>0?'rgba(22,163,74,.07)':t.pnl<0?'rgba(220,38,38,.07)':'transparent'}"><td>${d.trades.length-i}</td><td>${t.date}</td><td><b>${t.symbol}</b></td><td class="${t.side=='BUY'?'g':'r'}"><b>${t.side}</b></td><td>${t.entry}<br><span class="mu">${t.time} · ${t.why_in}</span></td><td class="r">${t.sl}<br><span class="mu">risk ${t.risk}</span></td><td>${t.t1}${t.t1_time?`<br><span class="g">hit ${t.t1_time}</span>`:''}</td><td>${t.t3}</td><td><b>${t.why}</b><br><span class="mu">${t.exit_price} at ${t.exit_time}</span></td><td class="${cl(t.net_pts)}">${t.net_pts>0?'+':''}${t.net_pts}</td><td>${t.qty}</td><td class="${cl(t.pnl)}"><b>${t.pnl>0?'+':''}${t.pnl.toLocaleString('en-IN')}</b></td><td class="${cl(t.R)}">${t.R}</td></tr>`).join('')}</table></div></details></details>`
 }catch(e){$('#btst').textContent='Error: '+e}}
const istStr=()=>new Date().toLocaleString('en-IN',{timeZone:'Asia/Kolkata',weekday:'long',day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
function mktOpen(){const p=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',weekday:'short',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date()),g=t=>p.find(x=>x.type==t).value,m=(+g('hour')%24)*60+ +g('minute');return !['Sat','Sun'].includes(g('weekday'))&&m>=555&&m<=930}
setInterval(()=>{$('#clk').innerHTML=istStr()+' IST · '+(mktOpen()?'<b class="g">Market OPEN</b>':'<b class="r">Market CLOSED</b>')},1000);
const PK='pcr_'+istDay();let PH=[];try{PH=JSON.parse(localStorage.getItem(PK)||'[]')}catch(e){}
const spark=(a,c)=>{if(a.length<2)return '<div class="mu">Trend banel (page ughada thev)</div>';const lo=Math.min(...a),hi=Math.max(...a),r=(hi-lo)||1,W=220,Hh=44;return `<svg viewBox="0 0 ${W} ${Hh}" style="width:100%;height:50px"><polyline fill="none" stroke="${c}" stroke-width="2" points="${a.map((v,i)=>`${i/(a.length-1)*W},${Hh-4-(v-lo)/r*(Hh-8)}`).join(' ')}"/></svg>`};
const mp=(n,o)=>o?`<div style="margin:6px 0"><b>${n}</b> spot ${o.spot} · Max Pain <b>${o.maxpain}</b> (${o.spot-o.maxpain>=0?'+':''}${Math.round(o.spot-o.maxpain)} pts)<br>OI Support <b class="g">${o.support}</b> · OI Resistance <b class="r">${o.resistance}</b><br><span class="mu">Expiry ${o.expiry} (${o.dte} days)</span></div>`:`<div class="mu">${n}: n/a</div>`;
async function loadPulse(){try{const d=await(await fetch('/api/pulse')).json(),v=d.vix,o=d.nifty;
 if(o){PH.push([clk(),o.pcr]);if(PH.length>400)PH.shift();try{localStorage.setItem(PK,JSON.stringify(PH))}catch(e){}}
 const vl=v?(v.last<13?'Calm':v.last<18?'Normal':v.last<25?'Elevated':'Fear'):'',pl=o?(o.pcr>=1.2?'Bullish (put writing)':o.pcr<=.8?'Bearish (call writing)':'Neutral'):'';
 $('#pu').innerHTML=`<div class="box"><b>India VIX</b>${v?`<div class="big">${v.last} <span class="${cl(-v.pc)}" style="font-size:14px">${v.pc}%</span></div><span class="pill" style="background:${v.last<18?'var(--g)':v.last<25?'var(--y)':'var(--r)'}">${vl}</span>`:'<p class="mu">n/a</p>'}<p class="mu">Fear gauge. Rising VIX = bigger swings expected (use smaller size). Falling VIX = calmer market.</p></div>
 <div class="box"><b>Nifty PCR</b>${o?`<div class="big">${o.pcr}</div><span class="pill" style="background:${o.pcr>=1.2?'var(--g)':o.pcr<=.8?'var(--r)':'var(--y)'}">${pl}</span>${spark(PH.map(z=>z[1]),'#2563eb')}`:'<p class="mu">n/a</p>'}<p class="mu">Put OI ÷ Call OI. Above 1.2 = more put writing (support, bullish). Below 0.8 = more call writing (bearish).</p></div>
 <div class="box"><b>Max Pain &amp; Expiry</b>${mp('NIFTY',d.nifty)}${mp('BANKNIFTY',d.bank)}<p class="mu">Strike where option writers lose least. Price often drifts toward it near expiry.</p></div>
 <div class="box"><b>FII / DII (₹ Cr, cash)</b>${d.fii&&d.fii.length?d.fii.map(r=>`<div style="margin:6px 0">${r.cat} <span class="mu">${r.date}</span><br>Buy ${r.buy} · Sell ${r.sell} · Net <b class="${cl(parseFloat(String(r.net).replace(/,/g,'')))}">${r.net}</b></div>`).join(''):'<p class="mu">n/a</p>'}<p class="mu">Net buying by FII = money flowing in. FII selling with DII buying = domestic support.</p></div>`;
 $('#pust').textContent='· '+d.checked}catch(e){$('#pust').textContent='· error'}}
loadPulse();setInterval(loadPulse,60000);
const KEY=['NIFTY TOTAL MARKET','NIFTY 500','NIFTY 50','NIFTY BANK','NIFTY MIDCAP 100','NIFTY SMALLCAP 100'],BK='breadth_'+istDay();
let BH={},bm={},bnx=0,BSEL=KEY[0];try{BH=JSON.parse(localStorage.getItem(BK)||'{}');for(const k in BH){const h=BH[k],n=h.length;bm[k]={cur:h[n-1]&&{ts:h[n-1][0],a:h[n-1][1],d:h[n-1][2],u:h[n-1][3]},prev:n>1?{ts:h[n-2][0],a:h[n-2][1],d:h[n-2][2],u:h[n-2][3]}:null}}}catch(e){BH={};bm={}}
const f=n=>n.toLocaleString('en-IN'),dl=(n,bad)=>n==null?'<span class="mu">first reading</span>':n==0?'<span class="mu">±0</span>':`<span class="${(n>0)!=!!bad?'g':'r'}">${n>0?'▲ +'+f(n):'▼ '+f(-n)}</span>`;
const lab=r=>r>=2?['Strongly Bullish','var(--g)']:r>=1.2?['Bullish','var(--g)']:r>=.8?['Neutral','var(--y)']:r>=.5?['Bearish','var(--r)']:['Strongly Bearish','var(--r)'];
const clk=()=>new Date().toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Kolkata'}),sg=n=>n>=0?'▲ +'+n:'▼ '+(-n);
function brChart(h){if(h.length<2)return '<p class="mu">Chart banta jail: pratyek minutala navin reading yeil (page ughada thev).</p>';
 const W=680,Hc=230,L=48,R=44,T=14,B=26,pw=W-L-R,ph=Hc-T-B,A=h.map(z=>z[1]),D=h.map(z=>z[2]),lo=Math.min(...A,...D),hi=Math.max(...A,...D),pad=Math.max(1,(hi-lo)*.12),y0=lo-pad,y1=hi+pad,
 X=i=>L+i/(h.length-1)*pw,Y=v=>T+(1-(v-y0)/(y1-y0))*ph,tm=z=>z[4]||String(z[0]).slice(-8,-3),n=h.length-1;
 const path=a=>a.map((v,i)=>`${i?'L':'M'}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join('');
 let g='';for(let k=0;k<=4;k++){const v=y0+(y1-y0)*k/4;g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#e2e8f0"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end" font-size="11" fill="#64748b">${Math.round(v)}</text>`}
 const xs=[0,Math.floor(n/2),n].filter((v,i,a)=>a.indexOf(v)==i).map(i=>`<text x="${X(i)}" y="${Hc-8}" text-anchor="middle" font-size="11" fill="#64748b">${tm(h[i])}</text>`).join('');
 const dots=(a,c,nm)=>a.map((v,i)=>`<circle cx="${X(i)}" cy="${Y(v)}" r="${i==n?4:2.5}" fill="${c}"><title>${tm(h[i])} · ${nm} ${v}${i?' ('+(v-a[i-1]>=0?'+':'')+(v-a[i-1])+' vs prev)':''}</title></circle>`).join('');
 const bh=70,mid=bh/2,mx=Math.max(1,...h.slice(1).map((z,i)=>Math.max(Math.abs(z[1]-h[i][1]),Math.abs(z[2]-h[i][2])))),bw=Math.max(2,Math.min(10,pw/h.length/2.4));
 const bar=(dv,x,c,nm,z)=>`<rect x="${x}" y="${dv>=0?mid-dv/mx*(mid-4):mid}" width="${bw}" height="${Math.max(.5,Math.abs(dv)/mx*(mid-4))}" fill="${c}"><title>${tm(z)} ${nm} ${dv>=0?'+':''}${dv}</title></rect>`;
 const bars=h.slice(1).map((z,i)=>bar(z[1]-h[i][1],X(i+1)-bw-.5,'#16a34a','Advances',z)+bar(z[2]-h[i][2],X(i+1)+.5,'#dc2626','Declines',z)).join('');
 return `<svg viewBox="0 0 ${W} ${Hc}" style="width:100%;max-height:260px">${g}<path d="${path(A)}" fill="none" stroke="#16a34a" stroke-width="2.2"/><path d="${path(D)}" fill="none" stroke="#dc2626" stroke-width="2.2"/>${dots(A,'#16a34a','Advances')}${dots(D,'#dc2626','Declines')}
 <text x="${W-R+6}" y="${Y(A[n])+4}" font-size="12" font-weight="700" fill="#16a34a">${A[n]}</text><text x="${W-R+6}" y="${Y(D[n])+4}" font-size="12" font-weight="700" fill="#dc2626">${D[n]}</text>${xs}</svg>
 <div class="mu" style="text-align:center"><b class="g">Advances</b> ${sg(A[n]-A[0])} · <b class="r">Declines</b> ${sg(D[n]-D[0])} since ${tm(h[0])} · ${h.length} readings (1 min)</div>
 <svg viewBox="0 0 ${W} ${bh}" style="width:100%;max-height:90px"><line x1="${L}" x2="${W-R}" y1="${mid}" y2="${mid}" stroke="#94a3b8"/>${bars}</svg><div class="mu" style="text-align:center">Change vs previous reading: <span class="g">green = Advances</span>, <span class="r">red = Declines</span></div>`}
async function loadBr(){try{const d=await(await fetch('/api/breadth')).json();if(d.error){$('#brst').textContent='· '+d.error;return}
 d.items.forEach(x=>{const n={ts:d.ts,a:x.a,d:x.d,u:x.u},o=bm[x.name];if(!o)bm[x.name]={cur:n,prev:null};else{if(o.cur.ts!=n.ts)o.prev=o.cur;o.cur=n}
  if(KEY.includes(x.name)){const h=BH[x.name]=BH[x.name]||[];if(!h.length||h[h.length-1][0]!=d.ts){h.push([d.ts,x.a,x.d,x.u,clk()]);if(h.length>500)h.shift()}}});
 try{localStorage.setItem(BK,JSON.stringify(BH))}catch(e){}
 const main=d.items.find(x=>x.name==BSEL)||d.items.find(x=>x.name==KEY[1])||d.items[0],m=bm[main.name],p=m.prev,r=main.d?main.a/main.d:main.a,[lb,lc]=lab(r),h=BH[main.name]||[],f0=h[0];
 const W=600,Hh=120,mx=Math.max(1,...h.map(z=>Math.max(z[1],z[2]))),ln=i=>h.map((z,k)=>`${(k/Math.max(1,h.length-1))*W},${Hh-6-z[i]/mx*(Hh-12)}`).join(' ');
 $('#br').innerHTML=`<div class="box"><b style="font-size:16px">${main.name}</b> <span class="pill" style="background:${lc}">${lb}</span> <span class="mu">NSE data time: ${d.ts||'-'}</span>
 <div class="lv"><div>Advances now<b class="g">${f(main.a)}</b>${dl(p&&main.a-p.a)}<br>last: ${p?f(p.a):'-'}</div><div>Declines now<b class="r">${f(main.d)}</b>${dl(p&&main.d-p.d,1)}<br>last: ${p?f(p.d):'-'}</div>
 <div>Unchanged<b>${f(main.u)}</b>${dl(p&&main.u-p.u)}<br>last: ${p?f(p.u):'-'}</div><div>A/D ratio<b style="color:${lc}">${r.toFixed(2)}</b>${p&&p.d?'last: '+(p.a/p.d).toFixed(2):''}</div>
 <div>Since first reading today<b style="font-size:13px">${f0?`Adv ${main.a-f0[1]>=0?'+':''}${f(main.a-f0[1])} · Dec ${main.d-f0[2]>=0?'+':''}${f(main.d-f0[2])}`:'-'}</b>${f0?'was '+f(f0[1])+' / '+f(f0[2]):''}</div></div>
 ${brChart(h)}</div>
 <details open><summary><b>All indices breadth</b></summary><div class="tw"><table><tr><th>Index</th><th>Adv</th><th>Dec</th><th>Unch</th><th>A/D</th><th>Δ Adv vs last</th><th>Δ Dec vs last</th><th>Index %</th></tr>${d.items.filter(x=>KEY.includes(x.name)||x.key=='SECTORAL INDICES').map(x=>{const q=bm[x.name].prev;return `<tr><td><b>${x.name}</b></td><td class="g">${x.a}</td><td class="r">${x.d}</td><td>${x.u}</td><td>${x.d?(x.a/x.d).toFixed(2):'-'}</td><td>${dl(q&&x.a-q.a)}</td><td>${dl(q&&x.d-q.d,1)}</td><td class="${cl(x.pc)}">${x.pc}%</td></tr>`}).join('')}</table></div></details>`;
 $('#brst').textContent='· last checked '+d.checked;bnx=Date.now()+60000}catch(e){$('#brst').textContent='· error'}}
setInterval(()=>{const s=Math.max(0,Math.round((bnx-Date.now())/1000));$('#brc').textContent='Next check in '+s+'s'},1000);
loadBr();setInterval(loadBr,60000);
const SC={Positive:'var(--g)',Negative:'var(--r)',Neutral:'var(--mu)'},sl=s=>s>0?'Positive':s<0?'Negative':'Neutral';
let curTab='';function showTab(t){curTab=t;if(t=='sg')setTimeout(loadSG,0);if(t=='fo')setTimeout(loadFO,0);if(t=='scan')setTimeout(loadNT,0);document.querySelectorAll('.tab').forEach(e=>e.classList.toggle('on',e.classList.contains('t-'+t)));document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('act',a.dataset.t==t));try{history.replaceState(null,'','#'+t)}catch(e){}}
{const h=(location.hash||'').slice(1);showTab(['pulse','sg','fo','scan','news','comm','bt'].includes(h)?h:'pulse')}
function sgChart(c){const n=c.t.length;if(n<2)return '<p class="mu">Chart data n/a</p>';
 const W=720,Hc=300,L=52,R=10,T=10,B=22,s=c.sig,all=[...c.c,...c.ema,...c.vwap,...c.vwma,...c.st];if(s)all.push(s.target);
 const lo=Math.min(...all),hi=Math.max(...all),X=i=>L+i/(n-1)*(W-L-R),Y=v=>T+(1-(v-lo)/((hi-lo)||1))*(Hc-T-B),
 P=(a,col,w,dash)=>`<polyline fill="none" stroke="${col}" stroke-width="${w}" ${dash?`stroke-dasharray="${dash}"`:''} points="${a.map((v,i)=>X(i).toFixed(1)+','+Y(v).toFixed(1)).join(' ')}"/>`;
 let g='';for(let k=0;k<=4;k++){const v=lo+(hi-lo)*k/4;g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#e2e8f0"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end" font-size="11" fill="#64748b">${v.toFixed(0)}</text>`}
 const xs=[0,Math.floor((n-1)/2),n-1].map(i=>`<text x="${X(i)}" y="${Hc-6}" text-anchor="middle" font-size="11" fill="#64748b">${c.t[i]}</text>`).join('');
 const mk=s?`<line x1="${X(s.i)}" x2="${W-R}" y1="${Y(s.target)}" y2="${Y(s.target)}" stroke="#f97316" stroke-width="2" stroke-dasharray="6 3"/><text x="${W-R-4}" y="${Y(s.target)-4}" text-anchor="end" font-size="11" fill="#f97316">Target ${s.target}</text>
  <circle cx="${X(s.i)}" cy="${Y(s.entry)}" r="6" fill="${s.side=='BUY'?'#16a34a':'#dc2626'}"><title>${s.side} ${s.time} @ ${s.entry}</title></circle><text x="${X(s.i)}" y="${Y(s.entry)+(s.side=='BUY'?18:-10)}" text-anchor="middle" font-size="11" font-weight="700" fill="${s.side=='BUY'?'#16a34a':'#dc2626'}">${s.side}</text>`:'';
 return `<svg viewBox="0 0 ${W} ${Hc}" style="width:100%;max-height:340px">${g}${P(c.vwma,'#94a3b8',1.4)}${P(c.vwap,'#14b8a6',1.6)}${P(c.ema,'#8b5cf6',1.6)}${P(c.c,'#2563eb',2)}${P(c.st,'#eab308',2.4)}${mk}${xs}</svg>
 <div class="mu" style="text-align:center"><b style="color:#2563eb">— Price</b> · <b style="color:#8b5cf6">— EMA 21</b> · <b style="color:#14b8a6">— VWAP</b> · <b style="color:#94a3b8">— VWMA 20</b> · <b style="color:#eab308">— Supertrend = Stop Loss</b> · <b style="color:#f97316">- - Target</b></div>`}
async function loadSG(){try{const d=await(await fetch(`/api/singhal?symbol=${$('#sgsym').value}&atr=${$('#sgatr').value}&mult=${$('#sgmul').value}&vol=${$('#sgvol').value}`)).json();
 if(d.error){$('#sgst').textContent='· '+d.error;return}
 const s=d.today.sig,l=d.live,nb=l.buy.filter(Boolean).length,ns=l.sell.filter(Boolean).length,star=n=>'★'.repeat(n)+'☆'.repeat(5-n),ok=b=>b?'<span class="g">✔</span>':'<span class="r">✘</span>',
 nm=['Price vs EMA 21 ('+l.ema+')','Price vs VWAP ('+l.vwap+')','Price vs VWMA 20 ('+l.vwma+')','Price vs Supertrend ('+l.st+')','3-min volume '+l.vol.toLocaleString('en-IN')+' vs avg '+l.vol_avg.toLocaleString('en-IN')],
 stc={'OPEN':'var(--y)','TARGET HIT':'var(--g)','SL HIT':'var(--r)'};
 let plan;if(s){const c=s.side=='BUY'?'var(--g)':'var(--r)';plan=`<div class="box" style="border-top:4px solid ${c}"><span class="pill" style="background:${c};font-size:14px">STRONG ${s.side}</span> <span class="mu">signal at ${s.time} IST · ${d.today.date}</span> <span class="pill" style="background:${stc[s.status]}">${s.status}</span>
  <div class="lv"><div>Entry<b>${s.entry}</b></div><div>Stop Loss (Supertrend)<b class="r">${s.sl}</b></div><div>Target (1:1)<b class="g">${s.target}</b></div><div>Risk = Reward<b>${s.risk} pts</b></div><div>${s.status=='OPEN'?'Open P&amp;L':'Result'}<b class="${cl(s.pts)}">${s.pts>0?'+':''}${s.pts} pts</b></div><div>Live Supertrend (trailing SL)<b>${l.st}</b></div></div>
  <p class="mu">One signal per day: aaj parat navin signal yenar nahi. Entry = signal bar cha close.</p></div>`}
 else plan=`<div class="box"><span class="pill" style="background:var(--mu);font-size:14px">NO SIGNAL YET</span> <span class="mu">${l.window?'Window open (09:31-15:00): 5 conditions ek sath jule ki signal yeil.':'Signal window (09:31-15:00 IST) baher / market band.'}</span>
  <p style="margin-top:8px"><b>BUY stars:</b> <span class="g" style="font-size:20px">${star(nb)}</span> &nbsp; <b>SELL stars:</b> <span class="r" style="font-size:20px">${star(ns)}</span></p></div>`;
 $('#sg').innerHTML=`<div class="two">${plan}<div class="box"><b>${d.name} ${l.price}</b> <span class="mu">(3-min bar ${l.bar})</span><table style="margin-top:8px"><tr><th>Condition</th><th>BUY</th><th>SELL</th></tr>${nm.map((t,i)=>`<tr><td>${t}</td><td>${ok(l.buy[i])}</td><td>${ok(l.sell[i])}</td></tr>`).join('')}<tr><td><b>Stars</b></td><td class="g">${star(nb)}</td><td class="r">${star(ns)}</td></tr></table></div></div>
 <div class="box" style="margin-top:12px">${sgChart(d.chart)}</div>
 <h2>Past days (same rules)</h2><div class="tw"><table><tr><th>Date</th><th>Signal</th><th>Time</th><th>Entry</th><th>SL</th><th>Target</th><th>Result</th></tr>${d.history.map(h=>h.sig?`<tr><td>${h.date}</td><td class="${h.sig.side=='BUY'?'g':'r'}"><b>${h.sig.side}</b></td><td>${h.sig.time}</td><td>${h.sig.entry}</td><td>${h.sig.sl}</td><td>${h.sig.target}</td><td><b style="color:${stc[h.sig.status]}">${h.sig.status}</b> (${h.sig.pts>0?'+':''}${h.sig.pts})</td></tr>`:`<tr><td>${h.date}</td><td colspan="6" class="mu">No signal</td></tr>`).join('')}</table></div>
 ${d.volume_proxy?'':'<p class="y">ETF volume nahi milala: volume condition fail dakhel (signal yenar nahi).</p>'}
 <p class="mu">Index la volume nasto, mhanun volume NIFTYBEES/BANKBEES ETF cha 3-min volume vaparla. 3-min bars 1-min data varun banvle. Volume threshold = pudhchya 20 bars cha average × tuza multiplier. Yahoo data thoda late asu shakto.</p>`;
 $('#sgst').textContent='· last checked '+d.checked;sgn=Date.now()+30000}catch(e){$('#sgst').textContent='· error'}}
let sgn=0;setInterval(()=>{if(curTab=='sg'){loadSG();}},30000);setInterval(()=>{const s=Math.max(0,Math.round((sgn-Date.now())/1000));$('#sgc').textContent=curTab=='sg'?'Next check in '+s+'s':''},1000);
async function loadNT(){try{const d=await(await fetch(`/api/newstrades?capital=${$('#cap').value}&risk=${$('#rk').value}`)).json();
 if(d.error){$('#ntst').textContent='· '+d.error;return}
 const pc=s=>`<span class="pill sm" style="background:${SC[s]}">${s}</span>`,hl=h=>h.map(n=>`<li>${pc(n.sentiment)} <a href="${n.link}" target="_blank" rel="noopener">${n.title}</a> <span class="mu">${n.src} · ${n.ago}</span></li>`).join('');
 $('#nt').innerHTML=(d.trades.length?d.trades.map(t=>{const sh=t.side=='SHORT',pos=t.news_net>0;return `<div class="box" style="margin-bottom:12px;border-left:4px solid ${pos?'var(--g)':'var(--r)'}">
  <div class="row"><b style="font-size:16px">${t.symbol}</b> <span class="mu">${t.name}</span> <span class="pill" style="background:${sh?'var(--r)':'var(--g)'}">${t.side}</span> <span class="pill" style="background:${col(t.verdict)}">${t.verdict}</span></div>
  <p>News: ${pc(pos?'Positive':'Negative')} <span class="mu">net ${t.news_net} · ${t.news_n} headline${t.news_n>1?'s':''}${t.official?' · <b>NSE official</b>':''}</span> · Price ₹${t.ltp} <b class="${cl(t.pchange)}">${t.pchange}%</b> ${t.confirm?'<span class="g">✔ price confirms news</span>':'<span class="r">✘ price not confirming</span>'}${t.against_mkt?' · <span class="y">⚠ against market (Nifty '+d.nifty+'%)</span>':''}</p>
  ${t.verdict.startsWith('AVOID')?'':`<div class="lv"><div>Entry ${t.trig?'(triggered)':'(break level)'}<b>₹${t.entry}</b></div><div>Stop Loss<b class="r">₹${t.sl}</b></div><div>T1 (1:1.5)<b class="g">₹${t.targets[0]}</b></div><div>T2 (1:2)<b class="g">₹${t.targets[1]}</b></div><div>T3 (1:3)<b class="g">₹${t.targets[2]}</b></div><div>Qty<b>${t.qty}</b>risk/sh ₹${t.risk_per_share}</div></div>`}
  <p class="mu">VWAP ${t.A?'✔':'✘'} · ORB ${t.orb_status} · Volume ${t.vr??'n/a'}x · Options ${t.op?t.op.label:'n/a'} · Score ${t.score}/7 · Risk gate: ${t.gate.map(g=>`<span class="${g[1]?'g':'r'}">${g[1]?'✔':'✘'} ${g[0]}</span>`).join(' · ')}</p><ul>${hl(t.heads)}</ul></div>`}).join(''):`<p class="mu">${d.price_ok?'Aaj konta stock fresh Positive/Negative news sobat nahi (kinva news stocks NIFTY 500 baher ahet).':'NSE price data nahi milala, trade plan banu shakat nahi.'}</p>`)
  +(d.news_only.length?`<details><summary class="mu">Price data nasleli news stocks (${d.news_only.length})</summary>${d.news_only.map(o=>`<p><b>${o.symbol}</b> net ${o.net}<ul>${hl(o.heads)}</ul></p>`).join('')}</details>`:'');
 $('#ntst').textContent='· last checked '+d.checked;ntn=Date.now()+60000}catch(e){$('#ntst').textContent='· error'}}
let ntn=0;setInterval(()=>{if(curTab=='scan')loadNT()},60000);setInterval(()=>{const s=Math.max(0,Math.round((ntn-Date.now())/1000));$('#ntc').textContent=curTab=='scan'?s+'s':''},1000);
const howto=d=>{const sp=d.spot,o=d.opt,call=d.direction=='CALL',nm=o?`${d.symbol} ${o.strike} ${o.type}`:(call?'CALL':'PUT'),ob=d.orb||{};
 return `<div class="box" style="background:#f8fafc;margin:8px 0"><b>Kasa trade karaycha (${d.market_open?'live':'market band: reference plan, next session sathi'}):</b><ol style="margin:6px 0 0;padding-left:18px"><li><b>Entry:</b> ${d.symbol} chi 5-min candle <b>₹${sp.entry} chya ${call?'varti':'khali'} close</b> jhali ki <b>${nm}</b> buy kara${o?` (premium ~₹${o.entry})`:''}. ORB: ${ob.status||'n/a'} (OR High ${ob.orh??'-'} / Low ${ob.orl??'-'}).</li><li><b>Stop Loss:</b> stock ₹${sp.sl} chya ${call?'khali':'varti'} geli tar bahar${o?` (option premium ~₹${o.sl}, ${o.loss}%)`:''}.</li><li><b>Targets:</b> T1 ₹${sp.targets[0]} (50% book + SL entry var), T2 ₹${sp.targets[1]}, T3 ₹${sp.targets[2]}${o?` → premium ~₹${o.targets[0]} / ₹${o.targets[1]} / ₹${o.targets[2]}`:''}.</li><li>VWAP ₹${d.vwap} ${call?'chya varti':'chya khali'} asel tevha ch trade ghya; 14:30 nantar navin entry nako.</li></ol></div>`};
let FOSEL='',fon=0;const star=n=>'★'.repeat(n)+'☆'.repeat(5-n),fpc=s=>`<span class="pill sm" style="background:${SC[s]}">${s}</span>`;
async function loadFO(){try{const d=await(await fetch('/api/fonews')).json();if(d.error){$('#fost').textContent='· '+d.error;return}
 $('#fo').innerHTML=(d.stocks.length?`<div class="pg">${d.stocks.map(s=>{const c=s.direction=='CALL'?'var(--g)':'var(--r)';return `<div class="box" style="cursor:pointer;border-top:4px solid ${c}" onclick="pickFO('${s.symbol}')"><b style="font-size:16px">${s.symbol}</b> ${s.ltp?`₹${s.ltp} <b class="${cl(s.pchange)}">${s.pchange}%</b>`:''}<br><span class="pill" style="background:${c}">${s.direction=='CALL'?'▲ CALL (CE)':'▼ PUT (PE)'}</span> <span style="color:#eab308">${star(s.stars)}</span>
  <p class="mu" style="margin:6px 0">${fpc(s.net>0?'Positive':'Negative')} net ${s.net} · ${s.n} news${s.official?' · NSE official':''}${s.confirm===false?' · <span class="r">price not confirming</span>':''}${s.against_mkt?' · ⚠ against market':''}</p><div style="font-size:12px">${s.head.title} <span class="mu">${s.head.src} · ${s.head.ago}</span></div><div class="mu" style="margin-top:6px">Click: trade plan →</div></div>`}).join('')}</div>`:'<p class="mu">Aaj F&amp;O stock chi fresh Positive/Negative news nahi.</p>')
 +`<h3 style="margin:18px 0 6px;font-size:15px">F&amp;O stocks chya latest news</h3><div class="tw"><table><tr><th>Time</th><th>Stock</th><th>Sentiment</th><th>Headline</th></tr>${d.items.map(x=>`<tr class="nr"><td class="mu">${x.time}<br>${x.ago}</td><td>${x.fo.map(f=>`<span class="chip" style="cursor:pointer" onclick="pickFO('${f}')"><b>${f}</b></span>`).join('')}</td><td>${fpc(x.sentiment)}</td><td><a href="${x.link}" target="_blank" rel="noopener">${x.title}</a><br><span class="mu">${x.src}</span></td></tr>`).join('')}</table></div>`;
 $('#fost').textContent='· last checked '+d.checked+' · Nifty '+d.nifty+'%'+(d.fo_ok?' · NSE live':' · NSE n/a → Yahoo + static F&O list');fon=Date.now()+60000;if(FOSEL)loadFOPlan()}catch(e){$('#fost').textContent='· error'}}
function pickFO(s){FOSEL=s;$('#fopl').innerHTML='<div class="sk"></div><div class="sk"></div>';loadFOPlan();const e=$('#fopl');if(e.scrollIntoView)e.scrollIntoView({behavior:'smooth',block:'start'})}
async function loadFOPlan(){if(!FOSEL)return;try{const d=await(await fetch(`/api/foplan?symbol=${encodeURIComponent(FOSEL)}&capital=${$('#cap').value}&risk=${$('#rk').value}&lot=${$('#folot').value||''}`)).json();
 if(d.error){$('#fopl').innerHTML=`<div class="box"><b>${FOSEL}</b><p class="y">${d.error}</p></div>`;return}
 const o=d.opt,c=d.direction=='CALL'?'var(--g)':'var(--r)',sp=d.spot,show=!d.verdict.startsWith('AVOID');
 $('#fopl').innerHTML=`<div class="box" style="border-top:4px solid ${c}"><div class="row"><b style="font-size:18px">${d.symbol}</b> <span class="mu">${d.name}</span> <span class="pill" style="background:${c}">${d.direction=='CALL'?'▲ CALL (CE)':'▼ PUT (PE)'}</span> <span class="pill" style="background:${col(d.verdict)}">${d.action}</span> <span class="chip">${d.source}</span></div>
 <p>Spot ₹${d.ltp} <b class="${cl(d.pchange)}">${d.pchange}%</b> · News ${fpc(d.net>0?'Positive':d.net<0?'Negative':'Neutral')} net ${d.net} · ${d.confirm?'<span class="g">✔ price confirms</span>':'<span class="r">✘ price not confirming</span>'}${d.against_mkt?' · <span class="y">⚠ against market</span>':''} · PCR ${d.pcr??'n/a'} · Max Pain ${d.maxpain??'n/a'}</p>
 ${show?`${howto(d)}<b>Stock (spot) levels</b><div class="lv"><div>Entry<b>₹${sp.entry}</b></div><div>Stop Loss<b class="r">₹${sp.sl}</b></div><div>T1 (1:1.5)<b class="g">₹${sp.targets[0]}</b></div><div>T2 (1:2)<b class="g">₹${sp.targets[1]}</b></div><div>T3 (1:3)<b class="g">₹${sp.targets[2]}</b></div></div>
 ${o?`${o.estimated?'<p class="y">⚠ NSE option chain nahi milali: premium model (realised volatility) ne estimate kela; strike ani expiry approx ahet. Broker madhe real strike/premium verify kara.</p>':''}<b>Option: ${d.symbol} ${o.strike} ${o.type}</b> <span class="mu">expiry ${o.expiry} (${o.dte} days) · lot ${o.lot??'n/a'} · LTP ₹${o.ltp} · IV ${o.iv}% · delta ${o.delta}</span>
 <div class="lv"><div>Buy at (premium)<b>₹${o.entry}</b></div><div>Stop Loss premium<b class="r">₹${o.sl}</b><span class="r">${o.loss}%</span></div><div>T1 premium<b class="g">₹${o.targets[0]}</b><span class="g">+${o.gain[0]}%</span></div><div>T2 premium<b class="g">₹${o.targets[1]}</b><span class="g">+${o.gain[1]}%</span></div><div>T3 premium<b class="g">₹${o.targets[2]}</b><span class="g">+${o.gain[2]}%</span></div>
 <div>Lots<b>${o.lots??'n/a'}</b>${o.lots===0?`<span class="r">1 lot risk ₹${(o.maxloss||0).toLocaleString('en-IN')} &gt; tuza max loss ₹${o.allow.toLocaleString('en-IN')}</span>`:o.cost?`cost ₹${o.cost.toLocaleString('en-IN')}`:''}</div><div>Max loss<b class="r">${o.maxloss?'₹'+o.maxloss.toLocaleString('en-IN'):'n/a'}</b></div></div>
 <p class="mu">${o.theta_warn?'<span class="y">⚠ Expiry javal ahe: theta (time decay) jast.</span> ':''}${o.spread!=null?'Bid-ask spread '+o.spread+'%'+(o.spread>5?' <span class="r">(jast, liquidity kami)</span>':'')+' · ':''}OI ${(o.oi||0).toLocaleString('en-IN')} · Volume ${(o.vol||0).toLocaleString('en-IN')} · Premiums Black-Scholes ne estimate (NSE IV varun), real premium thoda veglo asto.</p>
 ${o.chain.length?`<div class="tw"><table><tr><th>Strike</th><th>CE LTP</th><th>CE OI</th><th>PE LTP</th><th>PE OI</th></tr>${o.chain.map(r=>`<tr style="${r.atm?'background:rgba(37,99,235,.08);font-weight:700':''}"><td>${r.k}${r.atm?' (ATM)':''}</td><td>${r.ce??'-'}</td><td>${(r.coi||0).toLocaleString('en-IN')}</td><td>${r.pe??'-'}</td><td>${(r.poi||0).toLocaleString('en-IN')}</td></tr>`).join('')}</table></div>`:''}`:`<p class="y">${d.opt_error||'Option data nahi'}</p>`}`:`<p class="mu">News chi disha price confirm karat nahi, mhanun trade plan nahi (AVOID).</p>`}
 <ul>${d.heads.map(n=>`<li>${fpc(n.sentiment)} <a href="${n.link}" target="_blank" rel="noopener">${n.title}</a> <span class="mu">${n.src} · ${n.ago}</span></li>`).join('')}</ul>
 <p class="mu">Fakt option BUY (CE/PE). Option writing nahi. Educational, SEBI-registered advice nahi. Option premium kami hou shakto, SL nehmi lava.</p></div>`;
 }catch(e){$('#fopl').innerHTML='<div class="box y">Error: '+e+'</div>'}}
setInterval(()=>{if(curTab=='fo')loadFO()},60000);setInterval(()=>{const s=Math.max(0,Math.round((fon-Date.now())/1000));$('#foc').textContent=curTab=='fo'?s+'s':''},1000);
function render(d){const bu=d.bias=='BULLISH',be=d.bias=='BEARISH';
 let h=`<h2>Stage 1: Market Sentiment (Bullish vs. Bearish)</h2><div class="two">
 <div class="reg bu ${bu?'on':''}"><b>BULLISH MARKET REGIME${bu?'<span class="tag" style="background:var(--g)">TODAY</span>':''}</b>Nifty 50 &amp; Bank Nifty up, green sectors dominate.<br>Directive: <b>Long-only</b>. Scan top 2 green sectors. Avoid short selling.</div>
 <div class="reg be ${be?'on':''}"><b>BEARISH MARKET REGIME${be?'<span class="tag" style="background:var(--r)">TODAY</span>':''}</b>Indices lower, red breadth dominates.<br>Directive: <b>Short (Sell on Rise)</b>. Focus only on top losing sectors. No buying.</div></div>
 <p>Nifty 50 <b class="${cl(d.nifty)}">${d.nifty}%</b> · Bank Nifty <b class="${cl(d.banknifty)}">${d.banknifty}%</b> · Green sectors <b>${Math.round(d.green_ratio*100)}%</b>${d.bias=='NEUTRAL'?' · <b class="y">NEUTRAL → TAKE NO TRADE</b>':''}</p>`;
 h+=extra(d);
 const ord=bu?[...d.sectors].reverse():d.sectors;
 const act=(s,i)=>{if(Math.abs(s.pc)<.2)return'No Clear Trade Bias';if(be||bu){const w=be?s.pc>0:s.pc<0;if(w)return be?'Do NOT Short (Counter-trend Trap)':'Do NOT Buy (Counter-trend Trap)';return i==0?(be?'Primary Short Target (Drill Down)':'Primary Long Target (Drill Down)'):i==1?'Secondary Watchlist':'Neutral / Avoid'}return'Wait: no clear bias'};
 h+=`<h2>Stage 2: Sectoral Heatmap</h2><div class="tw"><table><tr><th>Sectoral Index</th><th>Current Status</th><th>% Change</th><th>Market Action Plan</th></tr>`+ord.map((s,i)=>`<tr><td><b>${s.name}</b></td><td>${stt(s.pc)}</td><td class="${cl(s.pc)}"><b>${s.pc}%</b></td><td>${act(s,i)}</td></tr>`).join('')+'</table></div>';
 if(d.trades.length){h+=`<h2>Stage 3: Top Candidates</h2><div class="tw"><table><tr><th>Symbol</th><th>Sector</th><th>LTP (₹)</th><th>% Change</th><th>Volume</th><th>Selection Verdict</th></tr>`+d.trades.map((t,i)=>`<tr><td><b>${t.symbol}</b></td><td>${t.sector}</td><td>₹${t.ltp}</td><td class="${cl(t.pchange)}"><b>${t.pchange}%</b></td><td>${(t.volume||0).toLocaleString('en-IN')}</td><td><span class="pill" style="background:${col(t.verdict)}">${t.verdict}</span></td></tr>`).join('')+'</table></div>';
 h+=`<h2>The 4-Step Technical Verification</h2>`;
 d.trades.forEach(t=>{const sh=t.side=='SHORT',m=(b)=>`<span style="background:${b?'var(--g)':'var(--r)'}">${b?'✔':'✘'}</span>`;
  h+=`<div class="box" style="margin-bottom:14px"><b style="font-size:16px">${t.symbol}</b> <span class="mu">${t.name} · ${t.side}</span> <span class="pill" style="background:${col(t.verdict)}">${t.verdict}</span>
  ${t.verdict=='AVOID'?'':`<div class="lv"><div>Entry ${t.trig?'(triggered)':'(break level)'}<b>₹${t.entry}</b></div><div>Stop Loss<b class="r">₹${t.sl}</b></div><div>Target 1 (1:1.5)<b class="g">₹${t.targets[0]}</b></div><div>Target 2 (1:2)<b class="g">₹${t.targets[1]}</b></div><div>Target 3 (1:3)<b class="g">₹${t.targets[2]}</b></div><div>Quantity<b>${t.qty}</b>risk/share ₹${t.risk_per_share}</div></div>`}
  <div class="ck"><div>${m(t.A)}<b>A. VWAP ${sh?'Resistance':'Support'}</b><br>LTP ₹${t.ltp} vs VWAP ₹${t.vwap}. Must be ${sh?'below':'above'} VWAP.</div>
  <div>${m(t.B)}<b>B. ORB entry timer</b><br><b>${t.orb_status}</b>${t.trig?` · bar closed ${t.trig.time} @ ${t.trig.price}${t.trig.late?' (late = different trade)':''}`:''}<br>OR High ${t.orh??'-'} / Mid ${t.mid??'-'} / Low ${t.orl??'-'}</div>
  <div>${m(t.C)}<b>C. Sector Correlation</b><br>${t.sector} and stock must move together.</div>
  <div>${m(true)}<b>D. Risk-to-Reward &gt; 1:2</b><br>T2 = 1:2, T3 = 1:3.</div>
  <div>${m(t.V)}<b>E. Volume</b><br>${t.vr??'n/a'}x of 20-day avg (need ≥1.0x)</div>
  <div>${m(t.O)}<b>F. Option Chain</b><br>${t.op?`PCR ${t.op.pcr} · ${t.op.label}`:'Not in F&O / n/a'}</div></div>
  <p class="mu">Score <b>${t.score}/7</b> (VWAP, ORB, Sector, Volume, Options, News, Daily setup) · Setups: ${t.setups.join(', ')||'none'} · Stop rule: ${t.stop_rule}<br>Risk gate: ${t.gate.map(g=>`<span class="${g[1]?'g':'r'}">${g[1]?'✔':'✘'} ${g[0]}</span>`).join(' · ')}<br>${t.piv?` · Pivots S2 ${t.piv.s2} · S1 ${t.piv.s1} · P ${t.piv.p} · R1 ${t.piv.r1} · R2 ${t.piv.r2}`:''}${t.op?` · OI Support ${t.op.support} · OI Resistance ${t.op.resistance} · Max Pain ${t.op.maxpain}`:''}</p>
  <p><b>Moneycontrol news</b> · score <b class="${cl(t.news_score*(sh?-1:1))}">${t.news_score}</b></p><ul>${t.news.map(n=>`<li><span class="pill sm" style="background:${SC[n.sentiment]}">${n.sentiment}</span> <a href="${n.link}" target="_blank" rel="noopener">${n.title}</a> <span class="mu">${n.src} · ${n.ago}</span></li>`).join('')||'<li class="mu">No recent news found</li>'}</ul></div>`})}
 if(d.warnings)h+=`<p class="mu">${d.warnings.join('<br>')}</p>`;$('#out').innerHTML=h}
load();setInterval(load,30000);
</script></main></body></html>"""

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0" if "PORT" in os.environ else "127.0.0.1", port=port)
