"""
PSX Guardian Pro - news engine.

Reads public RSS feeds of Pakistani business media, keeps business/market news,
tags each item with the PSX companies it mentions and a simple rule-based
sentiment (positive / negative / neutral). Output: data/news.json
"""
import html
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import psx_fetch as pf

FEEDS = [
    ("Business Recorder", "https://www.brecorder.com/feeds/markets/"),
    ("Business Recorder", "https://www.brecorder.com/feeds/business-finance/companies"),
    ("Business Recorder", "https://www.brecorder.com/feeds/pakistan/business-economy"),
    ("BR Research", "https://www.brecorder.com/feeds/br-research/"),
    ("Profit", "https://profit.pakistantoday.com.pk/feed/"),
    ("Mettis Global", "https://mettisglobal.news/feed/"),
    ("ProPakistani", "https://propakistani.pk/category/business/feed/"),
    ("Dawn", "https://www.dawn.com/feeds/business"),
    ("Express Tribune", "https://tribune.com.pk/feed/business"),
]

# Extra names people use in headlines (symbol -> aliases)
ALIASES = {
    "OGDC": ["OGDCL", "Oil and Gas Development", "Oil & Gas Development"],
    "PPL": ["Pakistan Petroleum"], "MARI": ["Mari Petroleum", "Mari Energies", "Mari Gas"],
    "POL": ["Pakistan Oilfields"], "HUBC": ["Hubco", "Hub Power"], "ENGROH": ["Engro Holdings", "Engro Corporation", "Engro Corp"],
    "EFERT": ["Engro Fertilizers", "Engro Fertiliser"], "LUCK": ["Lucky Cement"], "MEBL": ["Meezan Bank"],
    "SYS": ["Systems Limited", "Systems Ltd"], "TRG": ["TRG Pakistan"], "PSO": ["Pakistan State Oil"],
    "NBP": ["National Bank of Pakistan", "National Bank"], "UBL": ["United Bank"], "MCB": ["MCB Bank"],
    "HBL": ["Habib Bank"], "BAFL": ["Bank Alfalah"], "BAHL": ["Bank Al Habib", "Bank AL Habib"],
    "FFC": ["Fauji Fertilizer Company", "Fauji Fertiliser Company"], "FCCL": ["Fauji Cement"],
    "DGKC": ["DG Khan Cement", "D.G. Khan Cement", "D G Khan Cement"], "MLCF": ["Maple Leaf Cement", "Maple Leaf"],
    "CHCC": ["Cherat Cement"], "KOHC": ["Kohat Cement"], "PIOC": ["Pioneer Cement"], "ATRL": ["Attock Refinery"],
    "NRL": ["National Refinery"], "SNGP": ["Sui Northern", "SNGPL"], "SSGC": ["Sui Southern", "SSGCL"],
    "PAEL": ["Pak Elektron"], "INDU": ["Indus Motor"], "HCAR": ["Honda Atlas"], "MTL": ["Millat Tractors"],
    "SEARL": ["Searle"], "ILP": ["Interloop"], "NML": ["Nishat Mills"], "KEL": ["K-Electric"], "PTC": ["PTCL"],
    "SAZEW": ["Sazgar"], "FABL": ["Faysal Bank"], "AKBL": ["Askari Bank"], "HMB": ["Habib Metropolitan"],
    "BOP": ["Bank of Punjab"], "EPCL": ["Engro Polymer"], "LOTCHEM": ["Lotte Chemical"], "FATIMA": ["Fatima Fertilizer"],
    "PSEL": ["Pakistan Services"], "GHNI": ["Ghandhara Industries"], "AIRLINK": ["Air Link", "Airlink"],
    "TPLP": ["TPL Properties"], "CNERGY": ["Cnergyico"], "PIBTL": ["Pakistan International Bulk"], "GAL": ["Ghandhara Automobiles"],
    "AGP": ["AGP Limited"], "PSX": ["Pakistan Stock Exchange Limited"],
}
# Uppercase words that look like tickers but are usually something else
NOT_TICKERS = {"PSX", "SBP", "IMF", "GDP", "CPI", "KSE", "USD", "PKR", "IPO", "CEO", "AGM", "EPS", "SECP", "FBR",
               "NCCPL", "CDC", "ECC", "OGRA", "NEPRA", "WAPDA", "LNG", "LPG", "RLNG", "CPEC", "PM", "US", "UK", "UAE",
               "IT", "AI", "OK", "EU", "FY", "MW", "GST", "FED", "PIA", "PM", "NA", "PTI", "PML", "PPP", "KP", "TV"}
STRIP_WORDS = r"\b(limited|ltd\.?|company|co\.|corporation|\(pvt\.?\)|plc|the)\b"

POS = [r"profit (?:rises|rose|jumps|jumped|surges|surged|up|grows|grew|soars|increases|increased|climbs)",
       r"\brecord\b", r"\bdividend\b", r"\bbonus\b", r"\bpayout\b", r"\bbeats?\b", r"\bupgrades?\b", r"\bexpansion\b",
       r"\bapproves?\b", r"\bgains?\b", r"\brall(?:y|ies)\b", r"\bsurges?\b", r"\bbullish\b", r"\brebounds?\b",
       r"\binflows?\b", r"net buyers?", r"\bhigher\b", r"\bjumps?\b", r"\bsoars?\b", r"\bboost", r"\bstrong\b",
       r"\bgrowth\b", r"\bwins?\b", r"\bsecures?\b", r"\bsigns?\b.*\b(deal|agreement|mou)\b", r"\ball-time high\b", r"\bdiscover", r"\bupbeat\b"]
NEG = [r"\bloss(?:es)?\b", r"\bfalls?\b", r"\bfell\b", r"\bdrops?\b", r"\bplunges?\b", r"\bslumps?\b", r"\bdeclin",
       r"\bbearish\b", r"sell-?off", r"\bpenalt", r"\bfined?\b", r"\bdefault", r"\bshut(?:down|s)?\b", r"\bstrike\b",
       r"\bdowngrade", r"profit (?:falls|fell|drops|dropped|declines|declined|down|plunges)", r"\boutflows?\b",
       r"net sellers?", r"circular debt", r"\bsuspend", r"\bhalts?\b", r"\bprobe\b", r"\blawsuit", r"\blower\b",
       r"\bweak", r"\bslides?\b", r"\btumbles?\b", r"profit-taking", r"\bcuts?\b", r"\bslash", r"\bsheds?\b", r"\bslips?\b"]


def _text(el, tag, ns=None):
    x = el.find(tag, ns) if ns else el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def clean(s, n=None):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"Copyright Business Recorder, \d{4}", "", s).strip()
    return s[:n].rsplit(" ", 1)[0] + "…" if n and len(s) > n else s


def parse_feed(xml_text, source):
    out = []
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        # some feeds have junk before <?xml
        i = xml_text.find("<rss")
        if i < 0:
            return out
        root = ET.fromstring(xml_text[i:].encode("utf-8"))
    for it in root.iter("item"):
        title = clean(_text(it, "title"))
        link = _text(it, "link") or _text(it, "guid")
        pub = _text(it, "pubDate")
        desc = clean(_text(it, "description"), 220)
        try:
            dt = parsedate_to_datetime(pub).astimezone(timezone.utc) if pub else None
        except (TypeError, ValueError):
            dt = None
        if title and link:
            out.append({"t": title, "u": link, "src": source, "d": dt.isoformat(timespec="minutes") if dt else None,
                        "x": desc})
    return out


def build_matchers(names):
    """names: {SYM: {n: name, ...}} -> list of (regex, sym, length)"""
    pats = []
    for sym, info in names.items():
        if info.get("debt"):
            continue
        aliases = set(ALIASES.get(sym, []))
        nm = (info.get("n") or "").strip()
        core = re.sub(STRIP_WORDS, "", nm, flags=re.I)
        core = re.sub(r"\s+", " ", core).strip(" .,-")
        if core and len(core) >= 6 and len(core.split()) >= 2:
            aliases.add(core)
        for a in aliases:
            pats.append((re.compile(r"(?<![\w])" + re.escape(a).replace(r"\ ", r"\s+") + r"(?![\w])", re.I), sym, len(a)))
        if len(sym) >= 3 and sym not in NOT_TICKERS and not sym.isdigit():
            pats.append((re.compile(r"(?<![\w$])" + re.escape(sym) + r"(?![\w])"), sym, len(sym)))  # case-sensitive
    return pats


def match_symbols(text, matchers):
    hits = []
    for rx, sym, ln in matchers:
        for m in rx.finditer(text):
            hits.append((m.start(), m.end(), sym))
    # drop matches fully inside a longer match (e.g. "Fauji Fertilizer" inside "Fauji Fertilizer Bin Qasim")
    keep = []
    for h in hits:
        if not any(o is not h and o[0] <= h[0] and o[1] >= h[1] and (o[1] - o[0]) > (h[1] - h[0]) and o[2] != h[2] for o in hits):
            keep.append(h[2])
    seen, out = set(), []
    for s in keep:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out[:6]


MKT_RX = re.compile(r"\b(KSE|PSX|stock market|stocks|bourse|equities|shares|benchmark index|index)\b", re.I)
MACRO_RX = re.compile(r"\b(SBP|policy rate|interest rate|inflation|CPI|IMF|budget|rupee|PKR|oil price|reserves|"
                      r"current account|remittances|T-bill|PIB|tax|FBR|circular debt|gas price|power tariff)\b", re.I)


def sentiment(title, desc=""):
    t, d = title.lower(), (desc or "").lower()
    sc = 0
    for p in POS:
        if re.search(p, t): sc += 2
        elif re.search(p, d): sc += 0.5
    for p in NEG:
        if re.search(p, t): sc -= 2
        elif re.search(p, d): sc -= 0.5
    lab = "pos" if sc >= 1.5 else ("neg" if sc <= -1.5 else "neu")
    return lab, round(sc, 1)


def fetch_news(names, previous=None, days=30, max_items=600):
    matchers = build_matchers(names)
    items = {i["u"]: i for i in (previous or [])}
    for src, url in FEEDS:
        try:
            r = pf._request("GET", url, retries=2, headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"})
            for it in parse_feed(r.text, src):
                text = it["t"] + " " + (it.get("x") or "")
                syms = match_symbols(text, matchers)
                mkt = bool(MKT_RX.search(it["t"]))
                macro = bool(MACRO_RX.search(it["t"]))
                if not (syms or mkt or macro or src in ("Business Recorder", "Mettis Global", "BR Research")):
                    continue
                lab, sc = sentiment(it["t"], it.get("x"))
                it.update({"s": syms, "mkt": mkt, "macro": macro, "sent": lab, "sc": sc})
                old = items.get(it["u"])
                if old and old.get("d"):
                    it["d"] = old["d"]
                items[it["u"]] = it
        except Exception as e:  # noqa: BLE001
            pf.warn(f"news feed {src} ({url}): {e}")
        time.sleep(0.3)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="minutes")
    out = [i for i in items.values() if (i.get("d") or now_iso) >= cutoff]
    for i in out:
        i.setdefault("d", now_iso)
    out.sort(key=lambda i: i["d"], reverse=True)
    return out[:max_items]


def stock_news_score(news, sym, days=7):
    """Net sentiment of recent news for one stock: (score, count)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rel = [n for n in news if sym in n.get("s", []) and n.get("d", "") >= cutoff]
    return sum(n.get("sc", 0) for n in rel), len(rel)
