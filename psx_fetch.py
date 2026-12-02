"""
PSX Guardian Pro - data fetcher for the PSX Data Portal (dps.psx.com.pk).

PSX has no official developer API, so this module reads the same public
pages/JSON the portal itself uses. Every parser is written to be tolerant:
if PSX changes a page, the affected field becomes None instead of crashing
the whole run, and the problem is recorded in data/meta.json -> "warnings".
"""
import json
import re
import time
from datetime import datetime, date

import requests
from bs4 import BeautifulSoup

BASE = "https://dps.psx.com.pk"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"),
    "Accept": "text/html,application/json,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
}

_session = requests.Session()
_session.headers.update(HEADERS)

WARNINGS = []


def warn(msg):
    WARNINGS.append(msg)
    print("WARN:", msg)


# ----------------------------------------------------------------- helpers
def _request(method, path, retries=3, **kw):
    url = path if path.startswith("http") else BASE + path
    last = None
    for attempt in range(retries):
        try:
            r = _session.request(method, url, timeout=30, **kw)
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:  # network hiccup
            last = str(e)
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{method} {url} failed: {last}")


def get(path, **kw):
    return _request("GET", path, **kw)


def post(path, data=None, **kw):
    return _request("POST", path, data=data, **kw)


def num(s):
    """'1,234.50' -> 1234.5 ; '(0.15)' -> -0.15 ; '12%' -> 12 ; '-'/'' -> None"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace(",", "").replace("Rs.", "").replace("Rs", "")
    t = t.replace("%", "").replace("—", "").replace("–", "").strip()
    if t in ("", "-", "--", "N/A", "n/a", "NA"):
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").strip()
    try:
        v = float(t)
    except ValueError:
        m = re.search(r"-?\d+(?:\.\d+)?", t)
        if not m:
            return None
        v = float(m.group(0))
    return -v if neg else v


DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%b %d, %Y", "%B %d, %Y",
                "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%y",
                "%b %d %Y"]


def parse_date(s):
    if not s:
        return None
    t = re.sub(r"\s+", " ", str(s).strip())
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(t, f).date()
        except ValueError:
            pass
    return None


def find_dates(s):
    """All dates inside a free-text string (book closure ranges etc.)."""
    out = []
    pats = [r"\d{1,2}/\d{1,2}/\d{2,4}", r"\d{1,2}-\d{1,2}-\d{4}", r"\d{4}-\d{2}-\d{2}",
            r"[A-Z][a-z]{2,8} \d{1,2}, \d{4}", r"\d{1,2}[ -][A-Z][a-z]{2,8}[ -]\d{2,4}"]
    for p in pats:
        for m in re.finditer(p, s or ""):
            d = parse_date(m.group(0))
            if d:
                out.append((m.start(), d))
    out.sort()
    return [d for _, d in out]


def table_rows(table):
    """Return (headers, rows) for a bs4 <table>, using text of th/td."""
    headers = []
    thead = table.find("thead")
    if thead:
        headers = [c.get_text(" ", strip=True) for c in thead.find_all(["th", "td"])]
    rows = []
    body = table.find("tbody") or table
    for tr in body.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if not cells:
            continue
        vals = [c.get_text(" ", strip=True) for c in cells]
        if not headers and all(c.name == "th" for c in cells):
            headers = vals
            continue
        if thead and tr.parent == thead:
            continue
        rows.append((vals, cells))
    return headers, rows


# ------------------------------------------------------------ JSON sources
def fetch_symbols():
    """[{symbol, name, sectorName, isETF, isDebt}]"""
    r = get("/symbols")
    data = r.json()
    if isinstance(data, dict):
        data = data.get("data", [])
    return data


def fetch_eod(symbol):
    """Daily bars oldest->newest: [{t: 'YYYY-MM-DD', o, c, v}] (PSX gives no daily high/low here)."""
    r = get(f"/timeseries/eod/{symbol}")
    js = r.json()
    rows = js.get("data", []) if isinstance(js, dict) else js
    bars = {}
    for row in rows or []:
        try:
            ts = int(row[0])
            c = float(row[1])
            v = float(row[2]) if len(row) > 2 and row[2] is not None else 0.0
            o = float(row[3]) if len(row) > 3 and row[3] not in (None, 0) else c
        except (TypeError, ValueError, IndexError):
            continue
        d = datetime.utcfromtimestamp(ts + 5 * 3600).date().isoformat()  # PKT date
        bars[d] = {"t": d, "o": o, "c": c, "v": v}
    return [bars[k] for k in sorted(bars)]


def fetch_intraday(symbol):
    """Today's ticks oldest->newest: [{ts, p, v}] where v = volume of that tick."""
    r = get(f"/timeseries/int/{symbol}")
    js = r.json()
    rows = js.get("data", []) if isinstance(js, dict) else js
    ticks = []
    for row in rows or []:
        try:
            ticks.append([int(row[0]), float(row[1]), float(row[2] or 0)])
        except (TypeError, ValueError, IndexError):
            continue
    ticks.sort(key=lambda x: x[0])
    # PSX may send cumulative volume; convert to per-tick if it never decreases
    vols = [t[2] for t in ticks]
    if len(vols) > 5 and all(b >= a for a, b in zip(vols, vols[1:])) and vols[-1] > 3 * max(vols[:3] + [1]):
        prev = 0
        for t in ticks:
            t[2], prev = max(t[2] - prev, 0), t[2]
    return [{"ts": t[0], "p": t[1], "v": t[2]} for t in ticks]


# ------------------------------------------------------------ HTML sources
MW_COLS = ["symbol", "sector", "listed", "ldcp", "open", "high", "low", "current", "change", "pchange", "volume"]


def parse_market_watch(html):
    soup = BeautifulSoup(html, "lxml")
    out = {}
    for table in soup.find_all("table"):
        headers, rows = table_rows(table)
        if len(rows) < 20:
            continue
        hmap = {}
        for i, h in enumerate(h.upper() for h in headers):
            if "SYMBOL" in h: hmap["symbol"] = i
            elif "SECTOR" in h: hmap["sector"] = i
            elif "LISTED" in h: hmap["listed"] = i
            elif "LDCP" in h: hmap["ldcp"] = i
            elif h == "OPEN": hmap["open"] = i
            elif h == "HIGH": hmap["high"] = i
            elif h == "LOW": hmap["low"] = i
            elif "CURRENT" in h: hmap["current"] = i
            elif "CHANGE" in h and "%" in h: hmap["pchange"] = i
            elif "CHANGE" in h: hmap["change"] = i
            elif "VOLUME" in h: hmap["volume"] = i
        if "symbol" not in hmap or "current" not in hmap:
            hmap = {k: i for i, k in enumerate(MW_COLS)}  # documented positional layout
        for vals, cells in rows:
            if len(vals) < len(MW_COLS):
                continue

            def cell(k):
                i = hmap.get(k)
                if i is None or i >= len(cells):
                    return None
                c = cells[i]
                return c.get("data-order") if c.get("data-order") not in (None, "") else vals[i]

            sym_cell = cells[hmap["symbol"]]
            sym = (sym_cell.get("data-order") or sym_cell.get("data-title") or vals[hmap["symbol"]]).strip()
            sym = sym.split()[0].upper() if sym else ""
            if not re.match(r"^[A-Z0-9\-]+$", sym):
                continue
            rec = {
                "s": sym,
                "sec": (cell("sector") or "").strip(),
                "idx": (cell("listed") or "").replace(" ", ""),
                "ldcp": num(cell("ldcp")), "o": num(cell("open")), "h": num(cell("high")),
                "l": num(cell("low")), "p": num(cell("current")), "ch": num(cell("change")),
                "chp": num(cell("pchange")), "v": num(cell("volume")),
            }
            if rec["p"] is not None:
                out[sym] = rec
        if out:
            break
    return out


def fetch_market_watch():
    return parse_market_watch(get("/market-watch").text)


def _lines(soup):
    return [l.strip() for l in soup.get_text("\n").split("\n") if l.strip()]


def _after(lines, label, start=0, stop_labels=None):
    lab = label.lower()
    for i in range(start, len(lines)):
        if lines[i].lower() == lab:
            return lines[i + 1] if i + 1 < len(lines) else None
    return None


QUOTE_LABELS = {
    "open": "Open", "high": "High", "low": "Low", "volume": "Volume", "ldcp": "LDCP",
    "pe": "P/E Ratio (TTM)", "range52": "52-Week Range", "chg1y": "1-Year Change",
    "chgytd": "YTD Change", "circuit": "Circuit Breaker", "dayrange": "Day Range",
    "var": "VAR", "haircut": "HAIRCUT",
}
PROFILE_LABELS = {
    "address": "ADDRESS", "website": "WEBSITE", "registrar": "REGISTRAR",
    "auditor": "AUDITOR", "fy_end": "Fiscal Year End",
}
EQUITY_LABELS = {"mcap_000": "Market Cap (000's)", "shares": "Shares", "face": "Face Value"}


def _range(s):
    if not s:
        return None, None
    parts = [num(x) for x in re.split(r"—|–| - |—|–", s) if x.strip()]
    parts = [p for p in parts if p is not None]
    return (parts[0], parts[-1]) if len(parts) >= 2 else (None, None)


def parse_company(html, symbol=""):
    """Parse /company/{SYMBOL}. Returns dict; missing items are None/empty."""
    soup = BeautifulSoup(html, "lxml")
    lines = _lines(soup)
    res = {"quote": {}, "profile": {}, "equity": {}, "fin_annual": None, "fin_quarterly": None,
           "ratios": None, "payouts": [], "ann": {"results": [], "board": [], "others": []}}

    q = res["quote"]
    for k, lab in QUOTE_LABELS.items():
        v = _after(lines, lab)
        if k in ("range52", "circuit", "dayrange"):
            q[k] = _range(v)
        else:
            q[k] = num(v)
    # price: first "Rs.<number>" on the page
    for l in lines[:400]:
        m = re.match(r"^Rs\.?\s*([\d,]+\.?\d*)$", l)
        if m:
            q["price"] = num(m.group(1))
            break

    p = res["profile"]
    for k, lab in PROFILE_LABELS.items():
        p[k] = _after(lines, lab)
    # business description: text after the heading until the next known heading
    for i, l in enumerate(lines):
        if l.upper() == "BUSINESS DESCRIPTION":
            desc = []
            for x in lines[i + 1:i + 12]:
                if x.upper() in ("KEY PEOPLE", "ADDRESS", "WEBSITE"):
                    break
                desc.append(x)
            p["description"] = " ".join(desc)[:1500]
        if l.upper() == "KEY PEOPLE":
            people = []
            for x in lines[i + 1:i + 20]:
                if x.upper() in ("ADDRESS", "WEBSITE", "REGISTRAR"):
                    break
                people.append(x)
            # pairs of (name, role)
            p["people"] = [{"name": people[j], "role": people[j + 1] if j + 1 < len(people) else ""}
                           for j in range(0, len(people), 2)]
    e = res["equity"]
    for k, lab in EQUITY_LABELS.items():
        e[k] = num(_after(lines, lab))
    ff = [lines[i + 1] for i, l in enumerate(lines[:-1]) if l.lower() == "free float"]
    for v in ff:
        if "%" in v:
            e["free_float_pct"] = num(v)
        else:
            e["free_float"] = num(v)

    # ---- tables: financials / ratios / announcements / payouts
    ann_tables = []
    for table in soup.find_all("table"):
        headers, rows = table_rows(table)
        if not rows:
            continue
        hdr = " ".join(headers).lower()
        labels = [r[0][0].lower() for r in rows if r[0]]
        if "title" in hdr and "date" in hdr:
            ann_tables.append(table)
            continue
        if "book closure" in hdr or ("details" in hdr and "date" in hdr):
            res["payouts"] = parse_payout_rows(headers, rows)
            continue
        if any(lab.startswith("eps") and "growth" not in lab for lab in labels):
            ncol = max(len(r[0]) for r in rows) - 1
            fin = {"cols": headers[-ncol:] if headers and ncol > 0 else [],
                   "rows": {r[0][0]: [num(x) for x in r[0][1:]] for r in rows if r[0]}}
            if any(re.search(r"\bQ[1-4]\b", c) for c in fin["cols"]):
                res["fin_quarterly"] = fin
            else:
                res["fin_annual"] = fin
            continue
        if any("margin" in lab or "peg" in lab or "growth" in lab for lab in labels):
            ncol = max(len(r[0]) for r in rows) - 1
            res["ratios"] = {"cols": headers[-ncol:] if headers and ncol > 0 else [],
                             "rows": {r[0][0]: [num(x) for x in r[0][1:]] for r in rows if r[0]}}
    # announcements: tabs appear in order Financial Results, Board Meetings, Others
    keys = ["results", "board", "others"]
    for i, t in enumerate(ann_tables[:3]):
        headers, rows = table_rows(t)
        items = []
        for vals, cells in rows[:25]:
            if len(vals) < 2:
                continue
            link = None
            for c in cells:
                a = c.find("a", href=True)
                if a:
                    link = a["href"]
                    if link.startswith("/"):
                        link = BASE + link
            d = parse_date(vals[0])
            items.append({"d": d.isoformat() if d else vals[0], "title": vals[1][:300], "url": link})
        res["ann"][keys[i]] = items
    if not res["payouts"]:
        res["payouts"] = payouts_from_announcements(res["ann"]["others"])
    return res


def fetch_company(symbol):
    return parse_company(get(f"/company/{symbol}").text, symbol)


# ---------------------------------------------------------------- payouts
def classify_payout(text):
    t = text.upper()
    kinds = []
    if "(D)" in t or "DIVIDEND" in t or re.search(r"\bD-\d{4}", t):
        kinds.append("D")
    if "(B)" in t or "BONUS" in t:
        kinds.append("B")
    if "(R)" in t or "RIGHT" in t:
        kinds.append("R")
    return kinds


def parse_payout_rows(headers, rows):
    """Generic payout table parser with tolerant header mapping."""
    H = [h.lower() for h in headers]

    def col(*keys):
        for i, h in enumerate(H):
            if any(k in h for k in keys):
                return i
        return None

    i_date = col("date", "announce")
    i_period = col("financial result", "period", "result")
    i_det = col("detail", "payout", "entitlement")
    i_bc = col("book closure", "closure")
    out = []
    for vals, _ in rows:
        if len(vals) < 2:
            continue
        g = lambda i: vals[i] if i is not None and i < len(vals) else ""
        details = g(i_det) or " ".join(vals)
        out.append(make_payout(g(i_date) or vals[0], g(i_period), details, g(i_bc)))
    return [p for p in out if p["kinds"]]


def make_payout(date_s, period, details, bc_s):
    pcts = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", details or "")]
    kinds = classify_payout(details or "")
    bcd = find_dates(bc_s or "")
    ann = parse_date(date_s) or (find_dates(date_s)[0] if find_dates(date_s) else None)
    per_share = None
    m = re.search(r"Rs\.?\s*([\d.]+)\s*/?\s*(?:per\s*)?share", details or "", re.I)
    if m:
        per_share = float(m.group(1))
    return {
        "ann": ann.isoformat() if ann else None,
        "period": (period or "").strip()[:60],
        "details": (details or "").strip()[:160],
        "pct": pcts[0] if pcts else None,
        "rs": per_share,
        "kinds": kinds,
        "bc_from": bcd[0].isoformat() if bcd else None,
        "bc_to": bcd[-1].isoformat() if len(bcd) > 1 else (bcd[0].isoformat() if bcd else None),
    }


def payouts_from_announcements(items):
    """Fallback: pick dividend/bonus/right notices out of the 'Others' announcements."""
    out = []
    for it in items or []:
        t = it.get("title", "")
        if not re.search(r"dividend|bonus|right", t, re.I):
            continue
        p = make_payout(it.get("d"), "", t, "")
        if p["kinds"]:
            p["from_announcement"] = True
            out.append(p)
    return out


def fetch_payouts(symbol):
    """Per-company payout history. The portal loads it with a POST (same call the
    /payouts page makes). Falls back to [] if the format is not recognised."""
    for method, kw in (("POST", {"data": {"symbol": symbol}}),
                       ("GET", {"params": {"symbol": symbol}})):
        try:
            r = _request(method, "/company/payouts", retries=2, **kw)
        except RuntimeError:
            continue
        txt = r.text
        try:
            js = r.json()
            rows = js.get("data", js) if isinstance(js, dict) else js
            out = []
            for row in rows or []:
                if isinstance(row, dict):
                    vals = list(row.values())
                    det = " ".join(str(v) for v in vals)
                    out.append(make_payout(str(vals[0]), "", det, det))
            out = [p for p in out if p["kinds"]]
            if out:
                return out
        except ValueError:
            pass
        soup = BeautifulSoup(txt, "lxml")
        for table in soup.find_all("table"):
            headers, rows = table_rows(table)
            res = parse_payout_rows(headers, rows)
            if res:
                return res
    return []


def today_pkt():
    return datetime.utcfromtimestamp(time.time() + 5 * 3600).date()


def to_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), default=str)


# ------------------------------------------------------ real daily OHLC
def parse_historical(html):
    """POST /historical returns one table: DATE, OPEN, HIGH, LOW, CLOSE, VOLUME."""
    soup = BeautifulSoup(html, "lxml")
    out = {}
    for table in soup.find_all("table"):
        headers, rows = table_rows(table)
        H = [h.upper() for h in headers]
        if not any("HIGH" in h for h in H):
            continue
        idx = {k: next((i for i, h in enumerate(H) if k in h), None) for k in ("DATE", "OPEN", "HIGH", "LOW", "CLOSE", "VOLUME")}
        if None in (idx["DATE"], idx["HIGH"], idx["LOW"]):
            continue
        for vals, cells in rows:
            def g(k):
                i = idx[k]
                if i is None or i >= len(cells):
                    return None
                return cells[i].get("data-order") or vals[i]
            d = parse_date(g("DATE"))
            if not d:
                continue
            out[d.isoformat()] = {"o": num(g("OPEN")), "h": num(g("HIGH")), "l": num(g("LOW")),
                                  "c": num(g("CLOSE")), "v": num(g("VOLUME"))}
    return out


def fetch_historical(symbol, months=3):
    """Real high/low for the last few months (one POST per month)."""
    t = today_pkt()
    y, m = t.year, t.month
    out = {}
    for _ in range(months):
        try:
            r = post("/historical", data={"month": m, "year": y, "symbol": symbol}, retries=2)
            out.update(parse_historical(r.text))
        except RuntimeError as e:
            warn(f"historical {symbol} {y}-{m}: {e}")
            break
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        time.sleep(0.15)
    return out
