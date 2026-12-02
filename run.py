"""
PSX Guardian Pro - pipeline runner (used by GitHub Actions).

  python scripts/run.py daily      # full refresh: prices, OHLC, financials, payouts, news, signals, backtest
  python scripts/run.py intraday   # market snapshot, intraday signals, news, index drivers (every ~30 min)

Universe = KSE-100 constituents + extra symbols in config/symbols.txt.
Set env UNIVERSE=ALLSHR to analyse every listed share (slower).
"""
import json
import os
import statistics as st
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))
import psx_fetch as pf  # noqa: E402
import analysis as an  # noqa: E402
import news as nw  # noqa: E402
import notify  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = os.path.join(ROOT, "data")
os.makedirs(os.path.join(DATA, "stock"), exist_ok=True)
INDICES = ["KSE100", "KSE30", "KMI30", "ALLSHR"]
WORKERS = int(os.environ.get("WORKERS", "4"))
OHLC_MONTHS = int(os.environ.get("OHLC_MONTHS", "3"))


def P(name):
    return os.path.join(DATA, name)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def extra_symbols():
    out = []
    try:
        for line in open(os.path.join(ROOT, "config", "symbols.txt"), encoding="utf-8"):
            s = line.split("#")[0].strip().upper()
            if s:
                out.append(s)
    except OSError:
        pass
    return out


def in_index(rec, name):
    return name in [x.strip().upper() for x in (rec.get("idx") or "").split(",")]


def is_shariah(rec):
    return in_index(rec, "KMIALLSHR") or in_index(rec, "KMI30") or in_index(rec, "KMI")


def build_universe(mw):
    mode = os.environ.get("UNIVERSE", "KSE100").upper()
    uni = [s for s, r in mw.items() if in_index(r, mode)] if mw else []
    if not uni:
        pf.warn("Universe empty from market-watch; using previous universe.json")
        uni = load(P("universe.json"), []) or []
    return sorted(set(uni) | set(extra_symbols()))


# ------------------------------------------------------------------ snapshot
def snapshot():
    try:
        mw = pf.fetch_market_watch()
    except Exception as e:  # noqa: BLE001
        pf.warn(f"market-watch failed: {e}")
        mw = {}
    if mw:
        names = load(P("names.json"), {}) or {}
        cols = ["s", "sec", "idx", "ldcp", "o", "h", "l", "p", "ch", "chp", "v"]
        pf.to_json(P("market.json"), {
            "asof": now_iso(), "cols": cols,
            "rows": [[r.get(k) for k in cols] for r in mw.values()],
            "names": {s: names[s]["n"] for s in mw if names.get(s, {}).get("n")},
            "secs": {s: names[s]["sec"] for s in mw if names.get(s, {}).get("sec")},
        })
    return mw


def index_data(intraday=False):
    out = load(P("indices.json"), {}) or {}
    bars_by = {}
    for ix in INDICES:
        try:
            if intraday:
                ticks = pf.fetch_intraday(ix)
                if ticks:
                    rec = out.setdefault(ix, {})
                    rec["last"] = ticks[-1]["p"]
                    rec["intraday"] = [[t["ts"], t["p"]] for t in ticks[::max(1, len(ticks) // 150)]]
                    if rec.get("prev"):
                        rec["chg"] = round(rec["last"] - rec["prev"], 2)
                        rec["chgp"] = round(rec["chg"] / rec["prev"] * 100, 2)
            else:
                bars = pf.fetch_eod(ix)
                bars_by[ix] = bars
                if len(bars) >= 2:
                    closes = [b["c"] for b in bars]
                    sw = an.swing_signal(bars) if len(bars) > 60 else {}
                    prev = out.get(ix, {})
                    out[ix] = {
                        "last": closes[-1], "prev": closes[-2],
                        "chg": round(closes[-1] - closes[-2], 2),
                        "chgp": round((closes[-1] - closes[-2]) / closes[-2] * 100, 2),
                        "hist": [[b["t"], round(b["c"], 2)] for b in bars[-1300:]] if ix == "KSE100" else
                                [[b["t"], round(b["c"], 2)] for b in bars[-260:]],
                        "trend": sw.get("label"), "score": sw.get("score"), "rsi": sw.get("rsi"),
                        "ret1m": an.returns(bars, 21), "ret1y": an.returns(bars, 250),
                        "drivers": prev.get("drivers"),
                    }
        except Exception as e:  # noqa: BLE001
            pf.warn(f"index {ix}: {e}")
        time.sleep(0.2)
    pf.to_json(P("indices.json"), out)
    return out, bars_by


def index_drivers(mw, ffcap, indices):
    """Approximate points contribution of each KSE-100 stock today
    (free-float market-cap weight x % change x previous index)."""
    k = indices.get("KSE100") or {}
    prev = k.get("prev") or ((k.get("last") or 0) - (k.get("chg") or 0))
    mem = [(s, ffcap[s], r.get("chp")) for s, r in mw.items()
           if in_index(r, "KSE100") and ffcap.get(s) and r.get("chp") is not None]
    tot = sum(f for _, f, _ in mem)
    if not tot or not prev:
        return None
    pts = sorted(([s, round(prev * f / tot * c / 100, 1), c] for s, f, c in mem), key=lambda x: x[1])
    return {"up": [p for p in pts[::-1] if p[1] > 0][:10], "down": [p for p in pts if p[1] < 0][:10], "approx": True}


# ------------------------------------------------------------------ news
def run_news():
    names = load(P("names.json"), {}) or {}
    prev = (load(P("news.json"), {}) or {}).get("items", [])
    items = nw.fetch_news(names, prev)
    pf.to_json(P("news.json"), {"asof": now_iso(), "items": items})
    return items


# ------------------------------------------------------------------ track record logs
def bars_after(bars, d):
    return [b for b in bars if b["t"] > d]


def update_signal_log(recs, today):
    """Forward (live) track record of weekly signals."""
    log = load(P("signal_log.json"), {"open": [], "closed": []}) or {"open": [], "closed": []}
    by = {x["sym"]: x for x in recs}
    still = []
    for e in log["open"]:
        x = by.get(e["s"])
        if not x:
            still.append(e)
            continue
        res = None
        after = bars_after(x["bars"], e["d"])
        for k, b in enumerate(after, 1):
            hi = b.get("h") or b["c"]
            lo = b.get("l") or b["c"]
            if e["side"] == "BUY":
                if lo <= e["stop"]: res = ("loss", e["stop"] / e["entry"] - 1, b["t"], k); break
                if hi >= e["t1"]: res = ("win", e["t1"] / e["entry"] - 1, b["t"], k); break
            else:
                if hi >= e["stop"]: res = ("loss", 1 - e["stop"] / e["entry"], b["t"], k); break
                if lo <= e["t1"]: res = ("win", 1 - e["t1"] / e["entry"], b["t"], k); break
        if res is None and len(after) >= 20:
            last = after[19]
            r = last["c"] / e["entry"] - 1
            res = ("time", r if e["side"] == "BUY" else -r, last["t"], 20)
        if res:
            e.update({"o": res[0], "r": round(res[1] * 100, 2), "x": res[2], "days": res[3]})
            log["closed"].append(e)
        else:
            if after:
                e["lp"] = after[-1]["c"]
            still.append(e)
    log["open"] = still
    open_syms = {e["s"] for e in still}
    for x in recs:
        sw = x["swing"]
        p = sw.get("plan") or {}
        if p.get("side") and x["sym"] not in open_syms and x["bars"] and x["bars"][-1]["t"] == today:
            log["open"].append({"s": x["sym"], "d": today, "side": p["side"], "entry": p["entry"],
                                "stop": p["stop"], "t1": p["t1"], "score": sw["score"]})
    log["closed"] = log["closed"][-500:]
    pf.to_json(P("signal_log.json"), log)
    return log


def update_intraday_log(sig_ticks, sig, today):
    log = load(P("intraday_log.json"), {"open": [], "closed": []}) or {"open": [], "closed": []}
    still = []
    for e in log["open"]:
        if e["d"] != today:  # session over: close at last seen price
            r = (e.get("lp", e["entry"]) / e["entry"] - 1) * (1 if e["side"] == "BUY" else -1)
            e.update({"o": "eod", "r": round(r * 100, 2)})
            log["closed"].append(e)
            continue
        ticks = [t for t in sig_ticks.get(e["s"], []) if t["ts"] > e["ts"]]
        res = None
        for t in ticks:
            p = t["p"]
            if e["side"] == "BUY":
                if p <= e["stop"]: res = ("loss", e["stop"] / e["entry"] - 1); break
                if p >= e["t1"]: res = ("win", e["t1"] / e["entry"] - 1); break
            else:
                if p >= e["stop"]: res = ("loss", 1 - e["stop"] / e["entry"]); break
                if p <= e["t1"]: res = ("win", 1 - e["t1"] / e["entry"]); break
        if ticks:
            e["lp"] = ticks[-1]["p"]
        if res:
            e.update({"o": res[0], "r": round(res[1] * 100, 2)})
            log["closed"].append(e)
        else:
            still.append(e)
    log["open"] = still
    taken = {(e["s"], e["side"]) for e in log["open"]} | {(e["s"], e["side"]) for e in log["closed"] if e["d"] == today}
    for s, v in sig.items():
        p = v.get("plan") or {}
        if abs(v.get("score", 0)) >= 40 and p.get("side") and (s, p["side"]) not in taken and v.get("asof"):
            log["open"].append({"s": s, "d": today, "ts": v["asof"], "side": p["side"], "entry": p["entry"],
                                "stop": p["stop"], "t1": p["t1"], "score": v["score"], "lp": p["entry"]})
    log["closed"] = log["closed"][-600:]
    pf.to_json(P("intraday_log.json"), log)
    return log


def log_stats(closed, side=None):
    tr = [{"r": e["r"], "days": e.get("days", 0)} for e in closed if e.get("r") is not None and (side is None or e["side"] == side)]
    s = an.summarize(tr)
    s.pop("last", None)
    s.pop("_trades", None)
    return s


# ------------------------------------------------------------------ intraday
def run_intraday(names_news=None):
    mw = snapshot()
    indices, _ = index_data(intraday=True)
    uni = load(P("universe.json")) or build_universe(mw)
    stocks = {s["s"]: s for s in (load(P("stocks.json"), {}) or {}).get("stocks", [])}
    ticks_by = {}

    def one(sym):
        try:
            ticks = pf.fetch_intraday(sym)
            ticks_by[sym] = ticks
            rec = mw.get(sym, {})
            return sym, an.intraday_signal(ticks, ldcp=rec.get("ldcp"), avg_daily_vol=stocks.get(sym, {}).get("avgv20"))
        except Exception as e:  # noqa: BLE001
            pf.warn(f"intraday {sym}: {e}")
            return sym, None

    with ThreadPoolExecutor(WORKERS) as ex:
        res = dict(ex.map(one, uni))
    sig = {s: v for s, v in res.items() if v}
    pf.to_json(P("intraday.json"), {"asof": now_iso(), "sig": sig})
    today = pf.today_pkt().isoformat()
    ilog = update_intraday_log(ticks_by, sig, today)
    # index drivers (approx)
    ffcap = {s: x.get("ffcap") for s, x in stocks.items() if x.get("ffcap")}
    drv = index_drivers(mw, ffcap, indices)
    if drv:
        indices.setdefault("KSE100", {})["drivers"] = drv
        pf.to_json(P("indices.json"), indices)
    news_items = names_news if names_news is not None else run_news()
    tr = load(P("track.json"), {}) or {}
    tr["intraday_live"] = log_stats(ilog["closed"])
    tr["intraday_recent"] = ilog["closed"][-25:][::-1]
    tr["intraday_open"] = ilog["open"]
    pf.to_json(P("track.json"), tr)
    if notify.enabled():
        stp = P("notify_state.json")
        state = notify.load_state(stp)
        msg = notify.intraday_message(ROOT, mw, sig, state, today)
        if msg and notify.send(msg):
            pf.to_json(stp, state)
    write_meta("intraday", len(sig), len(uni))
    return news_items


# ------------------------------------------------------------------ daily
def fetch_one(sym):
    """Network part for one symbol; keeps previous data if a source fails."""
    prev = load(P(f"stock/{sym}.json"), {}) or {}
    out = {"s": sym}
    try:
        out["bars"] = pf.fetch_eod(sym)
    except Exception as e:  # noqa: BLE001
        pf.warn(f"eod {sym}: {e}")
        out["bars"] = [{"t": b[0], "o": b[1], "c": b[2], "v": b[3], **({"h": b[4], "l": b[5]} if len(b) > 5 and b[4] else {})}
                       for b in prev.get("bars", [])]
    if OHLC_MONTHS > 0 and out["bars"]:
        try:
            hl = pf.fetch_historical(sym, OHLC_MONTHS)
            for b in out["bars"]:
                x = hl.get(b["t"])
                if x and x.get("h") and x.get("l"):
                    b["h"], b["l"] = x["h"], x["l"]
        except Exception as e:  # noqa: BLE001
            pf.warn(f"ohlc {sym}: {e}")
    try:
        out["comp"] = pf.fetch_company(sym)
    except Exception as e:  # noqa: BLE001
        pf.warn(f"company {sym}: {e}")
        out["comp"] = prev.get("comp_raw")
    comp = out["comp"] or {}
    if not comp.get("payouts") or all(p.get("from_announcement") for p in comp.get("payouts", [])):
        try:
            pays = pf.fetch_payouts(sym)
            if pays:
                comp["payouts"] = pays
        except Exception as e:  # noqa: BLE001
            pf.warn(f"payouts {sym}: {e}")
    out["comp"] = comp
    time.sleep(0.25)
    return out


def meetings_from(comp, today):
    out = []
    for it in ((comp.get("ann") or {}).get("board") or [])[:6]:
        ds = [d for d in pf.find_dates(it.get("title", "")) if d >= today]
        if ds:
            out.append({"d": ds[-1].isoformat(), "title": it["title"], "url": it.get("url")})
    return out


def run_daily():
    t0 = time.time()
    try:
        syms = pf.fetch_symbols()
        names = {d["symbol"]: {"n": d.get("name"), "sec": d.get("sectorName"),
                               "etf": d.get("isETF"), "debt": d.get("isDebt")}
                 for d in syms if d.get("symbol")}
        pf.to_json(P("names.json"), names)
    except Exception as e:  # noqa: BLE001
        pf.warn(f"symbols failed: {e}")
        names = load(P("names.json"), {}) or {}
    mw = snapshot()
    uni = build_universe(mw)
    pf.to_json(P("universe.json"), uni)
    indices, ibars = index_data(intraday=False)
    kbars = ibars.get("KSE100") or []
    regimes = an.regime_series(kbars)
    today = pf.today_pkt()
    try:
        news_items = run_news()
    except Exception as e:  # noqa: BLE001
        pf.warn(f"news: {e}")
        news_items = (load(P("news.json"), {}) or {}).get("items", [])

    with ThreadPoolExecutor(WORKERS) as ex:
        raw = list(ex.map(fetch_one, uni))

    # pass 1: technicals, fundamentals, dividends, backtest
    recs, all_trades, base_all = [], [], []
    for r in raw:
        sym, bars, comp = r["s"], r["bars"], r["comp"] or {}
        snap = mw.get(sym, {})
        if bars and snap.get("p") and bars[-1]["t"] < today.isoformat() and today.weekday() < 5 and snap.get("v"):
            bars = bars + [{"t": today.isoformat(), "o": snap.get("o") or snap["p"], "c": snap["p"], "v": snap["v"],
                            "h": snap.get("h"), "l": snap.get("l")}]
        price = snap.get("p") or (bars[-1]["c"] if bars else None) or comp.get("quote", {}).get("price")
        if not price:
            pf.warn(f"{sym}: no price, skipped")
            continue
        try:
            face = (comp.get("equity") or {}).get("face") or 10.0
            div = an.dividends(comp.get("payouts"), price, face, today)
            meets = meetings_from(comp, today)
            events = []
            for u in div["upcoming"]:
                if 0 <= (date.fromisoformat(u["bc_from"]) - today).days <= 10:
                    events.append(f"Book closure {u['bc_from']} ({u['details']}): ex-date ke baad price aksar payout jitni girti hai")
            for m in meets:
                if (date.fromisoformat(m["d"]) - today).days <= 10:
                    events.append(f"Board meeting {m['d']}: results/payout ke waqt zyada volatility")
            nsc = nw.stock_news_score(news_items, sym)
            S = an.series(bars, kbars) if len(bars) >= 60 else None
            swing = an.swing_signal(bars, kbars, regimes.get(bars[-1]["t"]) if bars else None, nsc, events, S=S)
            bt = an.backtest(bars, kbars, regimes, S=S) if S else None
            if bt and bt.get("n"):
                all_trades += bt.pop("_trades", [])
                if bt.get("base") is not None:
                    base_all.append(bt["base"])
            elif bt:
                bt.pop("_trades", None)
            fund = an.fundamentals(comp, price, bars)
        except Exception:  # noqa: BLE001
            pf.warn(f"analysis {sym}: {traceback.format_exc(limit=2)}")
            continue
        sec = names.get(sym, {}).get("sec") or snap.get("sec") or "Other"
        recs.append({"sym": sym, "bars": bars, "comp": comp, "snap": snap, "price": price, "swing": swing,
                     "fund": fund, "div": div, "sec": sec, "bt": bt, "meets": meets, "nsc": nsc})

    # sector medians (for valuation)
    by_sec = {}
    for x in recs:
        by_sec.setdefault(x["sec"], []).append(x)
    all_pe = [x["fund"]["pe"] for x in recs if x["fund"].get("pe") and 0 < x["fund"]["pe"] < 60]
    all_y = [x["div"]["yield"] for x in recs if x["div"].get("yield")]
    sec_pe, sec_yld = {}, {}
    for s, xs in by_sec.items():
        pes = [x["fund"]["pe"] for x in xs if x["fund"].get("pe") and 0 < x["fund"]["pe"] < 60]
        ys = [x["div"]["yield"] for x in xs if x["div"].get("yield")]
        sec_pe[s] = st.median(pes) if len(pes) >= 3 else (st.median(all_pe) if all_pe else None)
        sec_yld[s] = st.median(ys) if len(ys) >= 3 else (st.median(all_y) if all_y else None)

    # pass 2: valuation, score, files
    summary, events_up, events_ann, meetings = [], [], [], []
    for x in recs:
        sym, bars, comp, snap = x["sym"], x["bars"], x["comp"], x["snap"]
        val = an.fair_value(x["fund"], x["div"], x["price"], sec_pe.get(x["sec"]), sec_yld.get(x["sec"]))
        score, parts = an.guardian_score(val, x["fund"], x["div"], x["swing"])
        vols = [b["v"] for b in bars[-21:-1]]
        q = comp.get("quote") or {}
        eq = comp.get("equity") or {}
        name = names.get(sym, {}).get("n") or sym
        ffcap = (eq.get("mcap_000") or 0) * 1000 * ((eq.get("free_float_pct") or 100) / 100) or None
        bt = x["bt"] or {}
        summary.append({
            "s": sym, "n": name, "sec": x["sec"], "p": x["price"],
            "ch": snap.get("ch"), "chp": snap.get("chp"), "v": snap.get("v"),
            "idx": snap.get("idx"), "isl": is_shariah(snap), "pe": x["fund"].get("pe"), "eps": x["fund"].get("eps_ttm"),
            "fair": val["fair"], "up": val["upside"], "verdict": val["verdict"],
            "dps": x["div"]["dps_ttm"], "yld": x["div"]["yield"], "dy5": x["div"]["paid_years5"],
            "sw": {k: x["swing"].get(k) for k in ("label", "score", "plan", "rsi", "reasons", "rs3m", "relvol")},
            "score": score, "parts": parts,
            "r1m": an.returns(bars, 21), "r3m": an.returns(bars, 63), "r1y": an.returns(bars, 250),
            "w52": q.get("range52"), "avgv20": round(sum(vols) / len(vols)) if vols else None,
            "epsg": x["fund"].get("eps_growth"), "patq": x["fund"].get("pat_yoy_q"),
            "up_evt": x["div"]["upcoming"][0] if x["div"]["upcoming"] else None,
            "ffcap": ffcap, "mcap": (eq.get("mcap_000") or 0) * 1000 or None,
            "bt": {k: bt.get(k) for k in ("n", "win", "avg", "pf")} if bt.get("n") else None,
            "news7": x["nsc"][1], "nsent": round(x["nsc"][0], 1),
        })
        for u in x["div"]["upcoming"]:
            events_up.append(dict(u, s=sym, n=name, p=x["price"]))
        for m in x["meets"]:
            meetings.append(dict(m, s=sym, n=name))
        for cat, items in (comp.get("ann") or {}).items():
            for it in items[:8]:
                events_ann.append(dict(it, s=sym, cat=cat))
        snews = [n for n in news_items if sym in n.get("s", [])][:25]
        detail = {
            "s": sym, "n": name, "sec": x["sec"], "asof": now_iso(), "p": x["price"], "snap": snap, "isl": is_shariah(snap),
            "bars": [[b["t"], an.r2(b["o"]), an.r2(b["c"]), round(b["v"] or 0), an.r2(b.get("h")), an.r2(b.get("l"))]
                     for b in bars[-400:]],
            "quote": q, "profile": comp.get("profile"), "equity": eq,
            "fin_annual": comp.get("fin_annual"), "fin_quarterly": comp.get("fin_quarterly"),
            "ratios": comp.get("ratios"), "ann": comp.get("ann"),
            "fund": x["fund"], "div": x["div"], "val": val, "swing": x["swing"], "bt": x["bt"],
            "score": score, "parts": parts, "news": snews, "meetings": x["meets"],
            "sector_pe": an.r2(sec_pe.get(x["sec"])), "sector_yield": an.r2(sec_yld.get(x["sec"])),
            "comp_raw": comp,
        }
        pf.to_json(P(f"stock/{sym}.json"), detail)

    summary.sort(key=lambda r: -r["score"])
    events_up.sort(key=lambda e: e.get("bc_from") or "9999")
    events_ann.sort(key=lambda e: e.get("d") or "", reverse=True)
    meetings.sort(key=lambda m: m["d"])
    pf.to_json(P("stocks.json"), {"asof": now_iso(), "stocks": summary,
                                  "sector_pe": {k: an.r2(v) for k, v in sec_pe.items()},
                                  "sector_yield": {k: an.r2(v) for k, v in sec_yld.items()}})
    pf.to_json(P("events.json"), {"asof": now_iso(), "upcoming": events_up, "meetings": meetings,
                                  "announcements": events_ann[:300]})
    # track record
    slog = update_signal_log(recs, today.isoformat())
    agg = an.summarize(all_trades)
    agg.pop("_trades", None)
    agg.pop("last", None)
    if base_all:
        agg["base"] = round(st.mean(base_all), 2)
    tr = load(P("track.json"), {}) or {}
    tr.update({
        "asof": now_iso(), "backtest": agg,
        "backtest_rules": "Signal = score +20 cross; entry next-day open; stop 2xATR; target 1.5R; max 15 din",
        "weekly_live": log_stats(slog["closed"]), "weekly_live_buy": log_stats(slog["closed"], "BUY"),
        "weekly_live_sell": log_stats(slog["closed"], "SELL"),
        "weekly_recent": slog["closed"][-30:][::-1], "weekly_open": slog["open"],
    })
    pf.to_json(P("track.json"), tr)
    write_meta("daily", len(summary), len(uni), time.time() - t0)
    try:
        run_intraday(names_news=news_items)
    except Exception as e:  # noqa: BLE001
        pf.warn(f"intraday after daily: {e}")
    if notify.enabled():
        ind = load(P("indices.json"), {}) or {}
        notify.send(notify.daily_message(ind, summary, {"upcoming": events_up, "meetings": meetings},
                                         news_items, tr.get("weekly_live")))
    write_meta("daily", len(summary), len(uni), time.time() - t0)


def write_meta(mode, ok, total, secs=None):
    meta = load(P("meta.json"), {}) or {}
    meta[mode] = {"asof": now_iso(), "ok": ok, "total": total,
                  "secs": round(secs) if secs else None, "warnings": pf.WARNINGS[-60:],
                  "telegram": notify.enabled()}
    pf.to_json(P("meta.json"), meta)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if mode == "intraday":
        run_intraday()
    else:
        run_daily()
    print(f"done ({mode}); warnings: {len(pf.WARNINGS)}")
