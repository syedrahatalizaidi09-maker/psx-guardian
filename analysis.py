"""
PSX Guardian Pro - analysis engine (pure Python, no pandas needed).

Everything here is rule-based and explainable: each signal carries the list of
reasons that produced it, so the user can judge it instead of trusting a black box.
"""
import math
import statistics as st
from datetime import date, datetime, timedelta


# ============================================================== indicators
def ema(vals, n):
    out, k, prev = [], 2 / (n + 1), None
    for v in vals:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def sma(vals, n):
    out = []
    for i in range(len(vals)):
        out.append(sum(vals[i - n + 1:i + 1]) / n if i >= n - 1 else None)
    return out


def rsi(vals, n=14):
    if len(vals) < n + 1:
        return [None] * len(vals)
    out = [None] * len(vals)
    gains = [max(vals[i] - vals[i - 1], 0) for i in range(1, n + 1)]
    losses = [max(vals[i - 1] - vals[i], 0) for i in range(1, n + 1)]
    ag, al = sum(gains) / n, sum(losses) / n
    out[n] = 100 - 100 / (1 + ag / al) if al else 100.0
    for i in range(n + 1, len(vals)):
        d = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def macd(vals, f=12, s=26, sig=9):
    ef, es = ema(vals, f), ema(vals, s)
    line = [a - b for a, b in zip(ef, es)]
    signal = ema(line, sig)
    return line, signal, [a - b for a, b in zip(line, signal)]


def true_range_proxy(bars):
    """PSX EOD feed has open/close but no high/low: use max of the three gaps."""
    out = [abs(bars[0]["c"] - bars[0]["o"])]
    for i in range(1, len(bars)):
        pc, o, c = bars[i - 1]["c"], bars[i]["o"], bars[i]["c"]
        out.append(max(abs(c - pc), abs(o - pc), abs(c - o)))
    return out


def atr(bars, n=14):
    tr = true_range_proxy(bars)
    return ema(tr, n)


def weekly_bars(bars):
    weeks = {}
    for b in bars:
        d = date.fromisoformat(b["t"])
        key = d.isocalendar()[:2]
        w = weeks.get(key)
        if w is None:
            weeks[key] = {"t": b["t"], "o": b["o"], "c": b["c"], "v": b["v"],
                          "hi": max(b["o"], b["c"]), "lo": min(b["o"], b["c"])}
        else:
            w["c"] = b["c"]
            w["v"] += b["v"]
            w["hi"] = max(w["hi"], b["o"], b["c"])
            w["lo"] = min(w["lo"], b["o"], b["c"])
            w["t"] = b["t"]
    return [weeks[k] for k in sorted(weeks)]


def swing_levels(closes, window=5, lookback=160):
    """Support/resistance from swing highs/lows, clustered within 1.5%."""
    c = closes[-lookback:]
    pts = []
    for i in range(window, len(c) - window):
        seg = c[i - window:i + window + 1]
        if c[i] == max(seg) or c[i] == min(seg):
            pts.append(c[i])
    pts.sort()
    clusters = []
    for p in pts:
        if clusters and abs(p - clusters[-1][-1]) / clusters[-1][-1] < 0.015:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    levels = [(sum(cl) / len(cl), len(cl)) for cl in clusters]
    return levels  # (price, touches)


def r2(x, nd=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, nd)


# ======================================================= swing (weekly) signal
def label_for(score):
    if score >= 50: return "Strong Buy"
    if score >= 20: return "Buy"
    if score > -20: return "Neutral"
    if score > -50: return "Sell"
    return "Strong Sell"


def true_range(bars):
    """Real true range when the bar has high/low (from /historical), else a proxy from open/close."""
    out = []
    for i, b in enumerate(bars):
        pc = bars[i - 1]["c"] if i else b["o"]
        h = b.get("h") or max(b["o"], b["c"])
        l = b.get("l") or min(b["o"], b["c"])
        out.append(max(h - l, abs(h - pc), abs(l - pc), abs(b["c"] - pc)))
    return out


def series(bars, index_bars=None):
    """Pre-compute every indicator once, so the same rules can be scored for any day
    (today for the live signal, every past day for the backtest)."""
    n = len(bars)
    c = [b["c"] for b in bars]
    o = [b["o"] for b in bars]
    v = [b["v"] for b in bars]
    hi = [b.get("h") or max(b["o"], b["c"]) for b in bars]
    lo = [b.get("l") or min(b["o"], b["c"]) for b in bars]
    S = {"n": n, "c": c, "o": o, "v": v, "hi": hi, "lo": lo, "t": [b["t"] for b in bars],
         "real_hl": [bool(b.get("h")) for b in bars]}
    S["e20"], S["e50"], S["e200"] = ema(c, 20), ema(c, 50), ema(c, 200)
    S["rsi"] = rsi(c)
    _, _, S["mh"] = macd(c)
    S["atr"] = ema(true_range(bars), 14)
    S["avgv20"] = [sum(v[i - 20:i]) / 20 if i >= 20 else None for i in range(n)]
    S["hi20"] = [max(c[i - 20:i]) if i >= 20 else None for i in range(n)]
    S["lo20"] = [min(c[i - 20:i]) if i >= 20 else None for i in range(n)]
    # weekly EMA10/EMA30 "as of each day" (completed weeks + today's close as the open week)
    k10, k30 = 2 / 11, 2 / 31
    we10, we30, wcount = [None] * n, [None] * n, [0] * n
    e10 = e30 = None
    done = 0
    cur_week = None
    last_close_of_week = None
    for i in range(n):
        wk = date.fromisoformat(S["t"][i]).isocalendar()[:2]
        if cur_week is not None and wk != cur_week:  # previous week completed
            e10 = last_close_of_week if e10 is None else last_close_of_week * k10 + e10 * (1 - k10)
            e30 = last_close_of_week if e30 is None else last_close_of_week * k30 + e30 * (1 - k30)
            done += 1
        cur_week = wk
        last_close_of_week = c[i]
        we10[i] = c[i] if e10 is None else c[i] * k10 + e10 * (1 - k10)
        we30[i] = c[i] if e30 is None else c[i] * k30 + e30 * (1 - k30)
        wcount[i] = done
    S["we10"], S["we30"], S["wcount"] = we10, we30, wcount
    # relative strength vs KSE-100 (3-month return difference)
    S["rs"] = [None] * n
    if index_bars:
        ix = {b["t"]: b["c"] for b in index_bars}
        ixc = [ix.get(t) for t in S["t"]]
        for i in range(63, n):
            a, b = ixc[i - 63], ixc[i]
            if a and b and c[i - 63]:
                S["rs"][i] = (c[i] / c[i - 63] - 1) * 100 - (b / a - 1) * 100
    return S


def score_at(S, i, regime=None, news=None, events=None):
    """Score -100..+100 for day i with the list of reasons. regime = KSE-100 score that day."""
    c = S["c"]
    cl = c[i]
    score, reasons = 0, []

    def add(pts, txt):
        nonlocal score
        score += pts
        reasons.append(("+" if pts > 0 else "") + str(pts) + "  " + txt)

    e20, e50, e200 = S["e20"][i], S["e50"][i], S["e200"][i]
    add(10 if cl > e50 else -10, f"Price {'upar' if cl > e50 else 'neeche'} EMA50 ({e50:.2f})")
    add(10 if e20 > e50 else -10, f"EMA20 {'>' if e20 > e50 else '<'} EMA50 (short-term trend {'up' if e20 > e50 else 'down'})")
    if i >= 199:
        add(10 if cl > e200 else -10, f"Price {'upar' if cl > e200 else 'neeche'} EMA200 (long-term trend)")
    if S["wcount"][i] >= 30:
        w10, w30 = S["we10"][i], S["we30"][i]
        add(8 if cl > w10 else -8, f"Weekly close {'upar' if cl > w10 else 'neeche'} weekly EMA10")
        add(7 if w10 > w30 else -7, f"Weekly EMA10 {'>' if w10 > w30 else '<'} EMA30")
    r = S["rsi"][i]
    if r is not None:
        if r > 80: add(-10, f"RSI {r:.0f}: bohat overbought, pullback ka khatra")
        elif r > 70: add(0, f"RSI {r:.0f}: overbought zone, naya entry ehtiyat se")
        elif r >= 50: add(10, f"RSI {r:.0f}: bullish momentum")
        elif r >= 40: add(-5, f"RSI {r:.0f}: kamzor momentum")
        elif r >= 30: add(-10, f"RSI {r:.0f}: bearish momentum")
        else: add(5, f"RSI {r:.0f}: oversold, bounce mumkin")
    mh = S["mh"]
    add(8 if mh[i] > 0 else -8, f"MACD histogram {'positive' if mh[i] > 0 else 'negative'}")
    for k in (0, 1, 2):
        j = i - k
        if j >= 1 and mh[j - 1] <= 0 < mh[j]:
            add(7, f"MACD bullish crossover ({k} din pehle)" if k else "MACD bullish crossover (aaj)")
            break
        if j >= 1 and mh[j - 1] >= 0 > mh[j]:
            add(-7, f"MACD bearish crossover ({k} din pehle)" if k else "MACD bearish crossover (aaj)")
            break
    avg = S["avgv20"][i]
    rv = S["v"][i] / avg if avg else None
    h20, l20 = S["hi20"][i], S["lo20"][i]
    if h20 is not None:
        if cl > h20 and rv and rv >= 1.5: add(20, f"20-din ka breakout ({h20:.2f}) {rv:.1f}x volume ke saath")
        elif cl > h20: add(10, f"20-din ki high ({h20:.2f}) se upar close")
        elif cl < l20 and rv and rv >= 1.5: add(-20, f"20-din ka breakdown ({l20:.2f}) {rv:.1f}x volume ke saath")
        elif cl < l20: add(-10, f"20-din ki low ({l20:.2f}) se neeche close")
        elif rv and rv >= 1.5:
            up = cl >= c[i - 1]
            add(8 if up else -8, f"{rv:.1f}x average volume {'up' if up else 'down'} day par")
    rs = S["rs"][i]
    if rs is not None:
        if rs > 5: add(8, f"KSE-100 se behtar: 3 mahine mein index se {rs:.1f}% zyada")
        elif rs < -5: add(-8, f"KSE-100 se kamzor: 3 mahine mein index se {abs(rs):.1f}% peeche")
    if regime is not None and score > 0:
        if regime <= -20: add(-10, "Market (KSE-100) ka trend kamzor: buy signals kam bharose ke")
        elif regime >= 20: add(5, "Market (KSE-100) ka trend saath de raha hai")
    if news:
        ns, cnt = news
        if ns >= 3: add(5, f"Pichle 7 din ki {cnt} khabrein zyada tar positive")
        elif ns <= -3: add(-5, f"Pichle 7 din ki {cnt} khabrein zyada tar negative")
    tv = avg * cl if avg else None
    if tv is not None and tv < 2.5e6:
        score = int(score * 0.7)
        reasons.append(f"Note: kam liquidity (avg ~Rs {tv/1e6:.1f}M rozana), signal ka wazan 30% kam kiya")
    for e in events or []:
        reasons.append("Note: " + e)
    return max(-100, min(100, score)), reasons, rv


def swing_signal(bars, index_bars=None, regime=None, news=None, events=None, S=None):
    """Live daily + weekly technical view for a 1-3 week trade."""
    if len(bars) < 60:
        return {"label": "No data", "score": 0, "reasons": ["60 din se kam price history"]}
    S = S or series(bars, index_bars)
    i = S["n"] - 1
    c = S["c"][i]
    score, reasons, rv = score_at(S, i, regime, news, events)
    a = S["atr"][i] or c * 0.02
    e20 = S["e20"][i]
    levels = swing_levels(S["c"])
    supports = sorted([p for p, n in levels if p < c * 0.995], reverse=True)
    resist = sorted([p for p, n in levels if p > c * 1.005])
    plan = {}
    if score >= 20:
        entry = c
        ext = (c - e20) / e20
        if ext > 0.05:
            entry = e20
            reasons.append(f"Note: price EMA20 se {ext*100:.1f}% upar hai, pullback par entry behtar ({e20:.2f})")
        sup = next((s for s in supports if entry - s <= 3 * a), None)
        stop = min(sup - 0.3 * a, entry - 1.2 * a) if sup else entry - 2 * a
        risk = entry - stop
        t1 = next((x for x in resist if x - entry >= 1.2 * risk), entry + 2 * risk)
        t2 = max(entry + 3 * risk, next((x for x in resist if x > t1 * 1.01), 0))
        plan = {"side": "BUY", "entry": entry, "stop": stop, "t1": t1, "t2": t2}
    elif score <= -20:
        res = next((x for x in resist if x - c <= 3 * a), None)
        plan = {"side": "SELL", "entry": c, "stop": (res + 0.3 * a) if res else c + 2 * a,
                "t1": supports[0] if supports else c - 2 * a,
                "t2": supports[1] if len(supports) > 1 else c - 3.5 * a}
    if plan:
        risk = abs(plan["entry"] - plan["stop"])
        plan["rr"] = abs(plan["t1"] - plan["entry"]) / risk if risk else None
        plan = {k: (r2(v) if isinstance(v, float) else v) for k, v in plan.items()}
    wc = [w["c"] for w in weekly_bars(bars)]
    wr = rsi(wc)
    return {
        "label": label_for(score), "score": score, "reasons": reasons, "plan": plan,
        "rsi": r2(S["rsi"][i], 1), "rsi_w": r2(wr[-1], 1) if wr and wr[-1] is not None else None,
        "ema20": r2(e20), "ema50": r2(S["e50"][i]), "ema200": r2(S["e200"][i]) if i >= 199 else None,
        "macd_h": r2(S["mh"][i], 3), "atr": r2(a), "relvol": r2(rv), "rs3m": r2(S["rs"][i], 1),
        "supports": [r2(x) for x in supports[:3]], "resist": [r2(x) for x in resist[:3]],
    }


def regime_series(index_bars):
    """KSE-100 own score for every date -> {date: score}"""
    if not index_bars or len(index_bars) < 60:
        return {}
    S = series(index_bars)
    out = {}
    for i in range(50, S["n"]):
        s, _, _ = score_at(S, i)
        out[S["t"][i]] = s
    return out


def backtest(bars, index_bars=None, regimes=None, hold=15, rr=1.5, S=None):
    """Replay the weekly rules over history. A trade opens at the next day's open when the
    score first crosses +20; stop = 2 ATR below, target = 1.5x risk; max 15 trading days.
    If stop and target are touched in the same bar we count a loss (conservative)."""
    if len(bars) < 120:
        return None
    S = S or series(bars, index_bars)
    n = S["n"]
    trades, prev, i = [], None, 60
    base = []
    while i < n - 2:
        sc, _, _ = score_at(S, i, (regimes or {}).get(S["t"][i]))
        if i + hold < n:
            base.append(S["c"][i + hold] / S["c"][i] - 1)
        if prev is not None and prev < 20 <= sc:
            entry = S["o"][i + 1] or S["c"][i + 1]
            risk = 2 * (S["atr"][i] or entry * 0.02)
            stop, tgt = entry - risk, entry + rr * risk
            res, j = None, i + 1
            while j < min(n, i + 1 + hold):
                lo_j = S["lo"][j] if S["real_hl"][j] else S["c"][j]
                hi_j = S["hi"][j] if S["real_hl"][j] else S["c"][j]
                if lo_j <= stop:
                    res = ("loss", stop / entry - 1, j)
                    break
                if hi_j >= tgt:
                    res = ("win", tgt / entry - 1, j)
                    break
                j += 1
            if res is None:
                j = min(n - 1, i + hold)
                res = ("time", S["c"][j] / entry - 1, j)
            trades.append({"d": S["t"][i + 1], "r": round(res[1] * 100, 2), "o": res[0], "days": res[2] - i})
            prev = sc
            i = res[2] + 1
            continue
        prev = sc
        i += 1
    return summarize(trades, base)


def summarize(trades, base=None):
    if not trades:
        return {"n": 0}
    rets = [t["r"] for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gp, gl = sum(wins), -sum(losses)
    out = {
        "n": len(trades), "win": round(len(wins) / len(trades) * 100, 1),
        "avg": round(st.mean(rets), 2), "avg_win": round(st.mean(wins), 2) if wins else 0,
        "avg_loss": round(st.mean(losses), 2) if losses else 0,
        "pf": round(gp / gl, 2) if gl else None,
        "days": round(st.mean(t.get("days", 0) for t in trades), 1),
        "last": trades[-5:],
    }
    if base:
        out["base"] = round(st.mean(base) * 100, 2)  # average 15-day return of a random entry
    out["_trades"] = trades
    return out


# ======================================================= intraday signal
def intraday_signal(ticks, ldcp=None, avg_daily_vol=None, now_ts=None):
    """Short-term (same-day) view from today's ticks: VWAP, 5-min EMAs/RSI,
    opening-range breakout and relative volume."""
    if not ticks or len(ticks) < 8:
        return {"label": "No data", "score": 0, "reasons": ["Aaj ke ticks kam hain / market band"]}
    p = [t["p"] for t in ticks]
    v = [t["v"] for t in ticks]
    last = p[-1]
    tv = sum(v)
    vwap = sum(a * b for a, b in zip(p, v)) / tv if tv else sum(p) / len(p)
    t0 = ticks[0]["ts"]
    # 5-minute bars
    bars = {}
    for t in ticks:
        k = (t["ts"] - t0) // 300
        b = bars.setdefault(k, {"o": t["p"], "h": t["p"], "l": t["p"], "c": t["p"], "v": 0})
        b["h"], b["l"], b["c"] = max(b["h"], t["p"]), min(b["l"], t["p"]), t["p"]
        b["v"] += t["v"]
    b5 = [bars[k] for k in sorted(bars)]
    c5 = [b["c"] for b in b5]
    e9, e21 = ema(c5, 9), ema(c5, 21)
    r5 = rsi(c5, 14) if len(c5) > 15 else [None]
    or_ticks = [t for t in ticks if t["ts"] - t0 <= 1800]
    or_hi, or_lo = max(x["p"] for x in or_ticks), min(x["p"] for x in or_ticks)
    day_hi, day_lo, opn = max(p), min(p), p[0]
    rng5 = st.mean([b["h"] - b["l"] for b in b5]) if b5 else last * 0.003

    score, reasons = 0, []

    def add(pts, txt):
        nonlocal score
        score += pts
        reasons.append(("+" if pts > 0 else "") + str(pts) + "  " + txt)

    dv = (last - vwap) / vwap * 100
    if dv > 0.15: add(25, f"Price VWAP ({vwap:.2f}) se {dv:.2f}% upar: buyers control mein")
    elif dv < -0.15: add(-25, f"Price VWAP ({vwap:.2f}) se {abs(dv):.2f}% neeche: sellers control mein")
    else: add(0, f"Price VWAP ({vwap:.2f}) ke qareeb")
    if len(c5) >= 21:
        add(20 if e9[-1] > e21[-1] else -20, f"5-min EMA9 {'>' if e9[-1] > e21[-1] else '<'} EMA21")
    r5v = r5[-1]
    if r5v is not None:
        if r5v > 75: add(-5, f"5-min RSI {r5v:.0f}: overbought")
        elif r5v >= 55: add(15, f"5-min RSI {r5v:.0f}: bullish")
        elif r5v <= 25: add(5, f"5-min RSI {r5v:.0f}: oversold bounce mumkin")
        elif r5v <= 45: add(-15, f"5-min RSI {r5v:.0f}: bearish")
    elapsed = ticks[-1]["ts"] - t0
    if elapsed > 1800:
        if last > or_hi: add(20, f"Opening range high ({or_hi:.2f}) breakout")
        elif last < or_lo: add(-20, f"Opening range low ({or_lo:.2f}) breakdown")
    if ldcp:
        chg = (last - ldcp) / ldcp * 100
        add(10 if chg > 0.5 else (-10 if chg < -0.5 else 0), f"LDCP se change {chg:+.2f}%")
    rel = None
    if avg_daily_vol:
        frac = min(max(elapsed / (6 * 3600), 0.08), 1)
        rel = tv / (avg_daily_vol * frac)
        if rel >= 1.5:
            pts = 10 if score > 0 else -10
            add(pts, f"Relative volume {rel:.1f}x: move mein wazan hai")
        elif rel < 0.6:
            reasons.append(f"Note: volume kam hai ({rel:.1f}x), signal kamzor")
            score = int(score * 0.7)
    score = max(-100, min(100, score))
    lab = label_for(score)
    plan = {}
    risk_min = max(1.5 * rng5, last * 0.004)
    if score >= 20:
        stop = min(vwap - 0.5 * rng5, last - risk_min) if last > vwap else last - risk_min
        risk = last - stop
        plan = {"side": "BUY", "entry": last, "stop": stop, "t1": last + 1.5 * risk, "t2": last + 2.5 * risk}
    elif score <= -20:
        stop = max(vwap + 0.5 * rng5, last + risk_min) if last < vwap else last + risk_min
        risk = stop - last
        plan = {"side": "SELL", "entry": last, "stop": stop, "t1": last - 1.5 * risk, "t2": last - 2.5 * risk}
    if plan:
        plan["rr"] = 1.5
        plan = {k: (r2(v) if isinstance(v, float) else v) for k, v in plan.items()}
    spark = [r2(x) for x in c5[-60:]]
    return {"label": lab, "score": score, "reasons": reasons, "plan": plan,
            "vwap": r2(vwap), "last": r2(last), "open": r2(opn), "hi": r2(day_hi), "lo": r2(day_lo),
            "or_hi": r2(or_hi), "or_lo": r2(or_lo), "relvol": r2(rel), "rsi5": r2(r5v, 1),
            "spark": spark, "ticks": len(ticks), "asof": ticks[-1]["ts"]}


# ======================================================= fundamentals
def row_get(fin, *keys):
    if not fin:
        return None
    for name, vals in fin["rows"].items():
        n = name.lower()
        if any(n.startswith(k) for k in keys):
            return vals
    return None


MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                       "august", "september", "october", "november", "december"], 1)}


def close_near(bars, d):
    best = None
    for b in bars:
        if b["t"] <= d.isoformat():
            best = b["c"]
        else:
            break
    return best


def fundamentals(comp, price, bars):
    """EPS, growth, margins and the company's own historical P/E."""
    q = comp.get("quote", {}) if comp else {}
    fa, fq = (comp or {}).get("fin_annual"), (comp or {}).get("fin_quarterly")
    out = {"pe": q.get("pe")}
    eps_a = row_get(fa, "eps")
    pat_a = row_get(fa, "profit after tax", "profit after taxation", "net profit", "profit")
    rev_a = row_get(fa, "sales", "revenue", "net sales", "total income", "mark-up earned", "gross premium", "turnover")
    eps_q = row_get(fq, "eps")
    pat_q = row_get(fq, "profit after tax", "profit after taxation", "net profit", "profit")
    pe = q.get("pe")
    eps_ttm = price / pe if pe and pe > 0 and price else None
    if eps_ttm is None and eps_a and eps_a[0] is not None:
        eps_ttm = eps_a[0]
    out["eps_ttm"] = r2(eps_ttm)
    out["fin_cols_a"] = fa["cols"] if fa else []
    out["eps_a"] = eps_a
    out["pat_a"] = pat_a
    out["rev_a"] = rev_a
    out["fin_cols_q"] = fq["cols"] if fq else []
    out["eps_q"] = eps_q
    out["pat_q"] = pat_q
    if eps_a and len(eps_a) >= 2 and eps_a[1]:
        out["eps_growth"] = r2((eps_a[0] - eps_a[1]) / abs(eps_a[1]) * 100, 1) if eps_a[0] is not None else None
    if eps_a and len(eps_a) >= 4 and eps_a[3] and eps_a[0] and eps_a[3] > 0 and eps_a[0] > 0:
        out["eps_cagr3"] = r2(((eps_a[0] / eps_a[3]) ** (1 / 3) - 1) * 100, 1)
    # latest quarter vs same quarter last year (PSX shows 4 quarters: Qn, ..., Qn last year)
    cols = out["fin_cols_q"]
    if pat_q and cols and len(pat_q) >= 4:
        import re
        m0 = re.search(r"Q([1-4])\D*(\d{4})", cols[0] or "")
        m3 = re.search(r"Q([1-4])\D*(\d{4})", cols[-1] or "")
        if m0 and m3 and m0.group(1) == m3.group(1) and pat_q[-1]:
            out["pat_yoy_q"] = r2((pat_q[0] - pat_q[-1]) / abs(pat_q[-1]) * 100, 1)
    if pat_a and rev_a and rev_a[0]:
        out["net_margin"] = r2(pat_a[0] / rev_a[0] * 100, 1) if pat_a[0] is not None else None
    # Own historical P/E at each fiscal year end
    fy = ((comp or {}).get("profile", {}) or {}).get("fy_end") or "June"
    mon = MONTHS.get(fy.strip().lower().split()[0], 6) if fy else 6
    hist = []
    if eps_a and fa and bars:
        for col, eps in zip(fa["cols"], eps_a):
            try:
                yr = int(str(col).strip()[:4])
            except ValueError:
                continue
            if not eps or eps <= 0:
                continue
            # fiscal year end date (+60 days so results were public)
            end = date(yr, mon, 28) + timedelta(days=60)
            c = close_near(bars, end)
            if c and bars[0]["t"] <= end.isoformat():
                pe_h = c / eps
                if 1 < pe_h < 60:
                    hist.append(pe_h)
    out["pe_hist_avg"] = r2(st.mean(hist), 1) if hist else None
    return out


# ======================================================= dividends
def biz_days_before(d, n):
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def dividends(payouts, price, face=10.0, today=None):
    today = today or date.today()
    face = face or 10.0
    cash, bonus, right, upcoming = [], [], [], []
    for p in payouts or []:
        ann = date.fromisoformat(p["ann"]) if p.get("ann") else None
        bc = date.fromisoformat(p["bc_from"]) if p.get("bc_from") else None
        dps = p.get("rs") or (p["pct"] / 100 * face if p.get("pct") is not None else None)
        rec = {"ann": p.get("ann"), "bc_from": p.get("bc_from"), "bc_to": p.get("bc_to"),
               "period": p.get("period"), "details": p.get("details"), "pct": p.get("pct"),
               "kinds": p.get("kinds"), "dps": r2(dps)}
        if "D" in p["kinds"]:
            cash.append((ann or bc, dps, rec))
        if "B" in p["kinds"]:
            bonus.append(rec)
        if "R" in p["kinds"]:
            right.append(rec)
        if bc and bc >= today:
            rec2 = dict(rec)
            rec2["last_buy"] = biz_days_before(bc, 2).isoformat()  # T+2 settlement, estimate
            rec2["ex_date"] = biz_days_before(bc, 1).isoformat()
            upcoming.append(rec2)
    yr_ago = today - timedelta(days=365)
    ttm = sum(d for a, d, _ in cash if a and a >= yr_ago and d)
    years = {}
    for a, d, _ in cash:
        if a and d:
            years[a.year] = years.get(a.year, 0) + d
    last5 = [today.year - i for i in range(0, 5)]
    paid_years = sum(1 for y in last5 if years.get(y))
    return {
        "dps_ttm": r2(ttm), "yield": r2(ttm / price * 100, 2) if price and ttm else 0.0,
        "paid_years5": paid_years, "by_year": {str(k): r2(v) for k, v in sorted(years.items())},
        "upcoming": upcoming, "history": [r for _, _, r in cash][:20],
        "bonus": bonus[:10], "right": right[:10],
    }


# ======================================================= valuation & score
def fair_value(f, div, price, sector_pe, sector_yield):
    methods = {}
    eps = f.get("eps_ttm")
    if eps and eps > 0:
        if sector_pe:
            methods["Sector P/E"] = eps * sector_pe
        if f.get("pe_hist_avg"):
            methods["Apna avg P/E"] = eps * f["pe_hist_avg"]
    if div.get("dps_ttm") and sector_yield and div["paid_years5"] >= 3:
        methods["Dividend yield"] = div["dps_ttm"] / (sector_yield / 100)
    vals = sorted(v for v in methods.values() if v and v > 0)
    if not vals or not price:
        return {"fair": None, "upside": None, "verdict": "N/A", "methods": {}}
    fair = st.median(vals)
    up = (fair - price) / price * 100
    verdict = "Undervalued" if up > 15 else ("Overvalued" if up < -15 else "Fair price")
    return {"fair": r2(fair), "upside": r2(up, 1), "verdict": verdict,
            "methods": {k: r2(v) for k, v in methods.items()}}


def guardian_score(val, f, div, swing):
    """0-100 composite: valuation 30, quality 25, dividend 15, technical 30."""
    parts = {}
    up = val.get("upside")
    parts["Valuation"] = 15 if up is None else max(0, min(30, 15 + up * 0.5))
    q = 12.5
    if f.get("eps_growth") is not None:
        q += max(-6, min(6, f["eps_growth"] / 5))
    if f.get("pat_yoy_q") is not None:
        q += max(-6, min(6, f["pat_yoy_q"] / 5))
    if f.get("eps_ttm") is not None and f["eps_ttm"] <= 0:
        q -= 8
    parts["Quality/Growth"] = max(0, min(25, q))
    d = div.get("yield") or 0
    parts["Dividend"] = max(0, min(15, d * 1.0 + div.get("paid_years5", 0) * 1.2))
    parts["Technical"] = max(0, min(30, 15 + (swing.get("score") or 0) * 0.15))
    total = sum(parts.values())
    return round(total), {k: round(v, 1) for k, v in parts.items()}


def returns(bars, days):
    if len(bars) <= days:
        return None
    a, b = bars[-days - 1]["c"], bars[-1]["c"]
    return r2((b - a) / a * 100, 1) if a else None
