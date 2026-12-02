"""
Optional Telegram alerts. Works only if the repo has two secrets:
  TELEGRAM_BOT_TOKEN  (from @BotFather)
  TELEGRAM_CHAT_ID    (your chat id, e.g. from @userinfobot)
Price alerts come from config/alerts.txt, e.g.  "LUCK > 800"  or  "HBL < 280".
"""
import json
import os
import re

import psx_fetch as pf

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def enabled():
    return bool(TOKEN and CHAT)


def send(text):
    if not enabled() or not text.strip():
        return False
    try:
        for part in [text[i:i + 3800] for i in range(0, len(text), 3800)]:
            pf._session.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                             data={"chat_id": CHAT, "text": part, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}, timeout=20)
        return True
    except Exception as e:  # noqa: BLE001
        pf.warn(f"telegram: {e}")
        return False


def read_alerts(root):
    out = []
    try:
        for line in open(os.path.join(root, "config", "alerts.txt"), encoding="utf-8"):
            m = re.match(r"^\s*([A-Za-z0-9\-]+)\s*([<>])\s*([\d.]+)", line.split("#")[0])
            if m:
                out.append((m.group(1).upper(), m.group(2), float(m.group(3))))
    except OSError:
        pass
    return out


def load_state(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fmt(x, d=2):
    return "—" if x is None else f"{x:,.{d}f}"


def intraday_message(root, mw, sig, state, today):
    """New strong intraday signals + price alerts + new announcements since last run."""
    sent = state.setdefault("sent", {})
    if state.get("day") != today:
        state["day"], sent = today, {}
        state["sent"] = sent
    lines = []
    strong = [(s, v) for s, v in sig.items() if abs(v.get("score", 0)) >= 50 and v.get("plan")]
    strong.sort(key=lambda x: -abs(x[1]["score"]))
    for s, v in strong[:8]:
        key = f"id:{s}:{v['plan']['side']}"
        if key in sent:
            continue
        sent[key] = 1
        p = v["plan"]
        lines.append(f"{'🟢' if p['side']=='BUY' else '🔴'} <b>{s}</b> {v['label']} ({v['score']:+d}) @ {fmt(p['entry'])}"
                     f" | SL {fmt(p['stop'])} | T1 {fmt(p['t1'])}")
    for s, op, lvl in read_alerts(root):
        p = (mw.get(s) or {}).get("p")
        if p is None:
            continue
        hit = (op == ">" and p >= lvl) or (op == "<" and p <= lvl)
        key = f"al:{s}{op}{lvl}"
        if hit and key not in sent:
            sent[key] = 1
            lines.append(f"🔔 <b>{s}</b> {fmt(p)} ({'upar' if op=='>' else 'neeche'} {fmt(lvl)})")
    if not lines:
        return ""
    return "⚡ <b>PSX Guardian · Intraday</b>\n" + "\n".join(lines)


def daily_message(indices, stocks, events, news, log_stats):
    k = indices.get("KSE100", {})
    lines = [f"📊 <b>PSX Guardian · Daily</b>",
             f"KSE-100: {fmt(k.get('last'), 0)} ({k.get('chgp', 0):+.2f}%) · Trend: {k.get('trend', '—')}"]
    buys = [x for x in stocks if (x.get("sw") or {}).get("score", 0) >= 20][:6]
    if buys:
        lines.append("\n<b>Weekly BUY setups</b>")
        for x in buys:
            p = x["sw"].get("plan") or {}
            lines.append(f"• <b>{x['s']}</b> {x['sw']['label']} ({x['sw']['score']:+d}) entry {fmt(p.get('entry'))}"
                         f" SL {fmt(p.get('stop'))} T1 {fmt(p.get('t1'))}")
    up = [e for e in events.get("upcoming", [])][:6]
    if up:
        lines.append("\n<b>Upcoming payouts</b>")
        for e in up:
            lines.append(f"• <b>{e['s']}</b> {e.get('details', '')} · last buy ~{e.get('last_buy')} · BC {e.get('bc_from')}")
    mt = events.get("meetings", [])[:5]
    if mt:
        lines.append("\n<b>Board meetings</b>")
        for m in mt:
            lines.append(f"• <b>{m['s']}</b> {m['d']}")
    imp = [n for n in news if n.get("s") and n.get("sent") != "neu"][:6]
    if imp:
        lines.append("\n<b>Company news</b>")
        for n in imp:
            lines.append(f"{'🟢' if n['sent']=='pos' else '🔴'} {', '.join(n['s'][:3])}: {n['t'][:110]}")
    if log_stats and log_stats.get("n"):
        lines.append(f"\nSignal track record (live): {log_stats['n']} trades, {log_stats['win']}% win, avg {log_stats['avg']:+.2f}%")
    lines.append("\n⚠️ Andaze hain, advice nahi. Stop-loss lazmi.")
    return "\n".join(lines)
