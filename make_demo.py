"""
Offline test harness: replaces network calls with synthetic data shaped like the
PSX Data Portal (HTML pages go through the real parsers). Used only for testing
on a machine without access to dps.psx.com.pk. Output goes to a temp data dir.
"""
import math
import os
import random
import sys
import time
from datetime import date, timedelta

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import psx_fetch as pf  # noqa: E402

random.seed(7)
SYMS = {
    "HBL": ("Habib Bank Limited", "COMMERCIAL BANKS", "December"),
    "MEBL": ("Meezan Bank Limited", "COMMERCIAL BANKS", "December"),
    "UBL": ("United Bank Limited", "COMMERCIAL BANKS", "December"),
    "MCB": ("MCB Bank Limited", "COMMERCIAL BANKS", "December"),
    "OGDC": ("Oil & Gas Development Company", "OIL & GAS EXPLORATION COMPANIES", "June"),
    "PPL": ("Pakistan Petroleum Limited", "OIL & GAS EXPLORATION COMPANIES", "June"),
    "MARI": ("Mari Energies Limited", "OIL & GAS EXPLORATION COMPANIES", "June"),
    "LUCK": ("Lucky Cement Limited", "CEMENT", "June"),
    "FCCL": ("Fauji Cement Company", "CEMENT", "June"),
    "DGKC": ("D.G. Khan Cement", "CEMENT", "June"),
    "FFC": ("Fauji Fertilizer Company", "FERTILIZER", "December"),
    "EFERT": ("Engro Fertilizers", "FERTILIZER", "December"),
    "SYS": ("Systems Limited", "TECHNOLOGY & COMMUNICATION", "December"),
    "PSO": ("Pakistan State Oil", "OIL & GAS MARKETING COMPANIES", "June"),
    "HUBC": ("Hub Power Company", "POWER GENERATION & DISTRIBUTION", "June"),
}
START = {"HBL": 300, "MEBL": 420, "UBL": 380, "MCB": 330, "OGDC": 270, "PPL": 190, "MARI": 640,
         "LUCK": 410, "FCCL": 48, "DGKC": 175, "FFC": 450, "EFERT": 215, "SYS": 160, "PSO": 430, "HUBC": 205}
TODAY = pf.today_pkt()


def series(sym, n=1300):
    rnd = random.Random(sym)
    drift = rnd.uniform(-0.0003, 0.0012)
    p = START[sym] / math.exp(drift * n) * rnd.uniform(0.8, 1.2)
    out, d = [], TODAY - timedelta(days=int(n * 1.45))
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        o = p * (1 + rnd.gauss(0, 0.004))
        p = max(1, p * math.exp(drift + rnd.gauss(0, 0.017) + 0.004 * math.sin(len(out) / 23)))
        out.append((d, o, p, abs(rnd.gauss(1e6, 4e5))))
    # last bar = today-ish
    return out


SER = {s: series(s) for s in SYMS}


def fake_symbols():
    return [{"symbol": s, "name": v[0], "sectorName": v[1], "isETF": False, "isDebt": False} for s, v in SYMS.items()]


def fake_eod(sym):
    if sym in ("KSE100", "KSE30", "KMI30", "ALLSHR"):
        base = {"KSE100": 158000, "KSE30": 48000, "KMI30": 230000, "ALLSHR": 98000}[sym]
        rnd = random.Random(sym)
        p, out, d = base * 0.6, [], TODAY - timedelta(days=500)
        while d < TODAY:
            d += timedelta(days=1)
            if d.weekday() < 5:
                p *= math.exp(0.0012 + rnd.gauss(0, 0.009))
                out.append({"t": d.isoformat(), "o": p, "c": p, "v": 3e8})
        return out
    return [{"t": d.isoformat(), "o": o, "c": c, "v": v} for d, o, c, v in SER[sym][:-1]]


def mw_html():
    rows = []
    for s in SYMS:
        d, o, c, v = SER[s][-1]
        ldcp = SER[s][-2][2]
        hi, lo = max(o, c) * 1.006, min(o, c) * 0.994
        idx = "KSE100,ALLSHR,KSE30" + (",KMIALLSHR,KMI30" if s in ("MEBL","OGDC","PPL","LUCK","FFC","SYS","HUBC","MARI","EFERT") else "")
        rows.append(f"<tr><td data-order='{s}'><a href='/company/{s}'>{s}</a></td><td>0807</td><td>{idx}</td>"
                    f"<td data-order='{ldcp:.2f}'>{ldcp:,.2f}</td><td>{o:,.2f}</td><td>{hi:,.2f}</td><td>{lo:,.2f}</td>"
                    f"<td data-order='{c:.2f}'>{c:,.2f}</td><td>{c-ldcp:,.2f}</td><td>{(c-ldcp)/ldcp*100:.2f}%</td>"
                    f"<td data-order='{int(v)}'>{int(v):,}</td></tr>")
    # filler rows so the table has > 20 rows (non-universe symbols)
    for i in range(10):
        rows.append(f"<tr><td>ZZX{i}</td><td>0801</td><td>ALLSHR</td><td>10</td><td>10</td><td>10.5</td><td>9.8</td>"
                    f"<td>10.2</td><td>0.2</td><td>2%</td><td>1,000</td></tr>")
    return ("<html><body><table><thead><tr><th>SYMBOL</th><th>SECTOR</th><th>LISTED IN</th><th>LDCP</th><th>OPEN</th>"
            "<th>HIGH</th><th>LOW</th><th>CURRENT</th><th>CHANGE</th><th>CHANGE (%)</th><th>VOLUME</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table></body></html>")


def company_html(sym):
    name, sector, fy = SYMS[sym]
    rnd = random.Random(sym + "c")
    c = SER[sym][-1][2]
    eps0 = c / rnd.uniform(4, 14)
    epsa = [eps0 * (1 - 0.1 * i + rnd.uniform(-0.08, 0.08)) for i in range(4)]
    yrs = [TODAY.year - 1 - i for i in range(4)]
    q = [eps0 / 4 * rnd.uniform(0.85, 1.15) for _ in range(4)]
    pe = c / eps0
    face = 10
    ann_rows, pay_rows = [], []
    for k in range(6):
        d = TODAY - timedelta(days=60 + 120 * k)
        pct = rnd.choice([15, 25, 35, 50, 75, 100])
        bc0 = d + timedelta(days=12)
        pay_rows.append(f"<tr><td>{d.strftime('%b %d, %Y')}</td><td>{d.strftime('%d/%m/%Y')}(Q)</td>"
                        f"<td>{pct}%(i) (D)</td><td>{bc0.strftime('%d/%m/%Y')} - {(bc0+timedelta(days=3)).strftime('%d/%m/%Y')}</td></tr>")
    if sym in ("FFC", "MEBL", "PPL"):  # upcoming payout
        bc0 = TODAY + timedelta(days=9)
        pay_rows.insert(0, f"<tr><td>{(TODAY-timedelta(days=3)).strftime('%b %d, %Y')}</td><td>30/09/{TODAY.year}(IIIQ)</td>"
                           f"<td>{'40%(ii) (D)' if sym!='PPL' else '10% (B)'}</td><td>{bc0.strftime('%d/%m/%Y')} - {(bc0+timedelta(days=4)).strftime('%d/%m/%Y')}</td></tr>")
    for k in range(4):
        d = TODAY - timedelta(days=20 + 45 * k)
        ann_rows.append(f"<tr><td>{d.strftime('%b %d, %Y')}</td><td>Financial results for the period ended</td><td><a href='/download/document/{k}.pdf'>View PDF</a></td></tr>")
    t = lambda rows, h: f"<table><thead><tr>{''.join('<th>'+x+'</th>' for x in h)}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
    fin_a = t([f"<tr><td>Sales</td>{''.join(f'<td>{e*1e5:,.0f}</td>' for e in epsa)}</tr>",
               f"<tr><td>Profit after Taxation</td>{''.join(f'<td>{e*1e4:,.0f}</td>' for e in epsa)}</tr>",
               f"<tr><td>EPS</td>{''.join(f'<td>{e:.2f}</td>' if e >= 0 else f'<td>({abs(e):.2f})</td>' for e in epsa)}</tr>"],
              [""] + [str(y) for y in yrs])
    qc = [f"Q{(3 - i) % 4 or 4} {TODAY.year if i < 3 else TODAY.year - 1}" for i in range(4)]
    qc = ["Q3 %d" % TODAY.year, "Q2 %d" % TODAY.year, "Q1 %d" % TODAY.year, "Q3 %d" % (TODAY.year - 1)]
    fin_q = t([f"<tr><td>Sales</td>{''.join(f'<td>{e*1e5:,.0f}</td>' for e in q)}</tr>",
               f"<tr><td>Profit after Taxation</td>{''.join(f'<td>{e*1e4:,.0f}</td>' for e in q)}</tr>",
               f"<tr><td>EPS</td>{''.join(f'<td>{e:.2f}</td>' for e in q)}</tr>"], [""] + qc)
    ratios = t(["<tr><td>Net Profit Margin (%)</td><td>9.84</td><td>7.39</td><td>8.48</td><td>7.55</td></tr>",
                "<tr><td>EPS Growth (%)</td><td>10.08</td><td>(0.15)</td><td>84.22</td><td>(9.93)</td></tr>",
                "<tr><td>PEG</td><td>0.75</td><td>(29.12)</td><td>0.03</td><td>(0.30)</td></tr>"], [""] + [str(y) for y in yrs])
    dv = lambda lab, val: f"<div class='stats_item'><div class='stats_label'>{lab}</div><div class='stats_value'>{val}</div></div>"
    return f"""<html><body>
<div class="quote__name">{name}</div><div class="quote__sector">{sector}</div><div class="quote__close">Rs.{c:,.2f}</div>
{dv('Open', f'{c*0.99:,.2f}')}{dv('High', f'{c*1.01:,.2f}')}{dv('Low', f'{c*0.98:,.2f}')}{dv('Volume', '74,442')}
{dv('Circuit Breaker', f'{c*0.9:.2f} — {c*1.1:.2f}')}{dv('Day Range', f'{c*0.98:.2f} — {c*1.01:.2f}')}
{dv('52-Week Range', f'{c*0.7:.2f} — {c*1.25:.2f}')}{dv('LDCP', f'{c:.2f}')}{dv('VAR', '12.00')}{dv('HAIRCUT','15.00')}
{dv('P/E Ratio (TTM)', f'{pe:.2f}')}{dv('1-Year Change', '-1.05%')}{dv('YTD Change', '-5.73%')}
<h2>Company Profile</h2><div>BUSINESS DESCRIPTION</div><p>{name} is a demo company used for offline testing.</p>
<div>KEY PEOPLE</div><div>Ali Khan</div><div>CEO</div><div>Sara Ahmed</div><div>Chairperson</div>
<div>ADDRESS</div><p>Karachi</p><div>WEBSITE</div><p>www.example.com</p><div>REGISTRAR</div><p>CDC</p>
<div>AUDITOR</div><p>A.F. Ferguson</p><div>Fiscal Year End</div><p>{fy}</p>
<h2>Equity Profile</h2>{dv("Market Cap (000's)", '446,099,184.73')}{dv('Shares', '1,466,852,508')}{dv('Face Value', f'{face:.2f}')}
{dv('Free Float', '586,741,003')}{dv('Free Float', '40.00%')}
<h2>Announcements</h2>{t(ann_rows, ['Date','Title','Document'])}{t([f"<tr><td>{TODAY.strftime('%b %d, %Y')}</td><td>Board meeting to consider half yearly results to be held on {(TODAY+timedelta(days=6)).strftime('%B %d, %Y')}</td><td></td></tr>"]+ann_rows[:1], ['Date','Title','Document'])}{t(ann_rows[:1], ['Date','Title','Document'])}
<h2>Financials</h2>{fin_a}{fin_q}<h2>Ratios</h2>{ratios}
<h2>Payouts</h2>{t(pay_rows, ['Date','Financial Results','Details','Book Closure'])}
</body></html>"""


def fake_intraday(sym):
    rnd = random.Random(sym + "i" + str(TODAY))
    if sym in SER:
        p = SER[sym][-2][2]
    else:
        p = {"KSE100": 158000, "KSE30": 48000, "KMI30": 230000, "ALLSHR": 98000}.get(sym, 100)
    ts0 = int(time.mktime(TODAY.timetuple())) + 4 * 3600 + 1800  # 09:30 PKT
    drift = rnd.uniform(-0.00012, 0.00015)
    out = []
    for i in range(0, 4 * 3600, 30):
        p *= math.exp(drift + rnd.gauss(0, 0.0012))
        out.append({"ts": ts0 + i, "p": round(p, 2), "v": abs(int(rnd.gauss(1500, 900)))})
    return out


def fake_hist(sym, months=3):
    out = {}
    for d, o, c, v in SER[sym][-66:-1]:
        out[d.isoformat()] = {"o": o, "h": max(o, c) * 1.008, "l": min(o, c) * 0.992, "c": c, "v": v}
    return out


def fake_news(names, previous=None, days=30, max_items=600):
    import news as nw
    from datetime import datetime, timedelta, timezone
    heads = [("Business Recorder", "Lucky Cement profit jumps 21pc, announces dividend"),
             ("Mettis Global", "KSE-100 sheds 800 points as investors book profits"),
             ("Profit", "OGDCL discovers new gas reserves in Sindh"),
             ("Dawn", "SBP keeps policy rate unchanged at 11pc"),
             ("Business Recorder", "Fauji Fertilizer Company posts record earnings, payout 40pc"),
             ("ProPakistani", "Systems Limited signs deal with Saudi bank"),
             ("Express Tribune", "Pakistan State Oil faces circular debt pressure, profit falls"),
             ("Business Recorder", "Meezan Bank to open 100 new branches"),
             ("BR Research", "Cement despatches decline 5pc in November")]
    m = nw.build_matchers(names)
    out = []
    for k, (src, t) in enumerate(heads):
        lab, sc = nw.sentiment(t)
        out.append({"t": t, "u": f"https://example.com/n{k}", "src": src,
                    "d": (datetime.now(timezone.utc) - timedelta(hours=5 * k)).isoformat(timespec="minutes"),
                    "x": "Demo summary text for offline testing.", "s": nw.match_symbols(t, m),
                    "mkt": bool(nw.MKT_RX.search(t)), "macro": bool(nw.MACRO_RX.search(t)), "sent": lab, "sc": sc})
    return out


def install():
    pf.fetch_symbols = fake_symbols
    pf.fetch_eod = fake_eod
    pf.fetch_market_watch = lambda: pf.parse_market_watch(mw_html())
    pf.fetch_company = lambda s: pf.parse_company(company_html(s), s)
    pf.fetch_payouts = lambda s: []
    pf.fetch_intraday = fake_intraday
    pf.fetch_historical = fake_hist
    import news as nw
    nw.fetch_news = fake_news


if __name__ == "__main__":
    install()
    import run  # noqa: E402
    run.run_daily()
    print("warnings:", pf.WARNINGS[:10])
