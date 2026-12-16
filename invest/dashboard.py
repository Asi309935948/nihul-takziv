"""Builds invest/dashboard.html (Hebrew, self-contained, no external files)
from invest/data/portfolio.json and invest/data/backtest.json."""
import datetime
import html
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402


def _load(name):
    p = os.path.join(core.DATA, name)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def ils(x):
    v = int(round(x))
    return ("-" if v < 0 else "") + "₪" + format(abs(v), ",")


def pct(x, sign=True):
    if abs(x) < 0.0005:
        x = 0.0
    return ("%+.1f%%" if sign else "%.1f%%") % (x * 100)


def cls(x):
    return "up" if x >= 0 else "down"


def line_chart(series, width=900, height=300, log=False, fmt=None):
    """series: list of (label, color, [(x_index, y), ...], dashed)."""
    import math
    pts = [p for _, _, s, _ in series for p in s]
    if not pts:
        return ""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    f = (lambda v: math.log(v)) if log else (lambda v: v)
    x0, x1 = min(xs), max(xs) or 1
    y0, y1 = f(min(ys)), f(max(ys))
    if y1 == y0:
        y1 = y0 + 1
    pad_l, pad_r, pad_t, pad_b = 70, 10, 10, 24
    W, H = width - pad_l - pad_r, height - pad_t - pad_b

    def X(x):
        return pad_l + (x - x0) / ((x1 - x0) or 1) * W

    def Y(y):
        return pad_t + (1 - (f(y) - y0) / (y1 - y0)) * H

    out = ['<svg viewBox="0 0 %d %d" class="chart" role="img">' % (width, height)]
    for k in range(5):
        yy = y0 + (y1 - y0) * k / 4
        val = math.exp(yy) if log else yy
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/>' % (pad_l, width - pad_r, Y(val), Y(val)))
        out.append('<text x="%d" y="%.1f" class="axis">%s</text>' % (pad_l - 6, Y(val) + 4, (fmt or str)(val)))
    for label, color, s, dashed in series:
        d = " ".join("%s%.1f,%.1f" % ("M" if i == 0 else "L", X(x), Y(y)) for i, (x, y) in enumerate(s))
        out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2.2" %s/>' % (
            d, color, 'stroke-dasharray="6 5"' if dashed else ""))
    out.append("</svg>")
    legend = "".join('<span><i style="background:%s"></i>%s</span>' % (c, html.escape(l)) for l, c, _, _ in series)
    return "".join(out) + '<div class="legend">%s</div>' % legend


def build():
    cfg = core.load_config()
    pf = _load("portfolio.json")
    bt = _load("backtest.json")
    parts = []

    # ------------------------------------------------- managed account ---
    st = _load("auto_status.json")
    if st:
        rows = "".join("<tr><td><b>%s</b></td><td>%.4g</td><td>$%.2f</td><td>$%.2f</td><td class='%s'>%s</td></tr>" % (
            s, p["qty"], p["avg_entry"], p["price"], cls(p["price"] / p["avg_entry"] - 1), pct(p["price"] / p["avg_entry"] - 1))
            for s, p in sorted(st["positions"].items()))
        prop = st.get("proposal")
        ptxt = ("הצעה %s מחכה לאישור שלך (%d פקודות)" % (prop["id"], prop["orders"])) if prop else "אין הצעה פתוחה"
        parts.append("""<section><h2>%s החשבון המנוהל: %s</h2>
<p>שווי <b>$%s</b> · מזומן $%s · עודכן %s · %s</p>
<div class="scroll"><table><tr><th>מניה</th><th>כמות</th><th>מחיר קנייה</th><th>מחיר</th><th>רווח/הפסד</th></tr>%s</table></div></section>""" % (
            "🔴" if st["live"] else "🟢", html.escape(st["broker"]), format(int(st["equity"]), ","),
            format(int(st["cash"]), ","), st["date"], ptxt, rows))

    # ---------------------------------------------------------- headline ---
    if pf and pf.get("history"):
        hist = pf["history"]
        cur = hist[-1]["value_ils"]
        start = pf["start_ils"]
        goal = cfg["goal_ils"]
        months = cfg["goal_months"]
        d0 = datetime.date.fromisoformat(pf["start_date"])
        dl = datetime.date.fromisoformat(hist[-1]["date"])
        end = d0 + datetime.timedelta(days=round(months * 30.44))
        elapsed = max((dl - d0).days, 0)
        total_days = (end - d0).days
        left = max((end - dl).days, 0)
        mult = goal / start
        target_now = start * mult ** (min(elapsed, total_days) / total_days)
        need_month = (goal / cur) ** (30.44 / left) - 1 if left > 0 and cur > 0 else None
        progress = max(0.0, min(1.0, (cur - start) / (goal - start))) if goal > start else 1
        parts.append("""
<section class="hero">
  <div class="kpi"><div class="label">שווי התיק (דמו)</div><div class="big">%s</div>
    <div class="%s">%s מההתחלה (%s)</div></div>
  <div class="kpi"><div class="label">היעד</div><div class="big">%s</div>
    <div>עד %s · נשארו %d ימים</div></div>
  <div class="kpi"><div class="label">איפה צריך להיות היום לפי המסלול</div><div class="big">%s</div>
    <div class="%s">%s מול המסלול</div></div>
  <div class="kpi"><div class="label">תשואה חודשית שנדרשת מעכשיו</div><div class="big">%s</div>
    <div>הבורסה האמריקאית עושה בממוצע כ-0.8%% בחודש</div></div>
</section>
<div class="bar"><div style="width:%.1f%%"></div></div>
<p class="muted">התקדמות ליעד: %.1f%% · התחלה %s ב-%s · מחיר דולר %.3f ₪</p>
""" % (ils(cur), cls(cur / start - 1), pct(cur / start - 1), ils(cur - start),
       ils(goal), end.strftime("%d/%m/%Y"), left,
       ils(target_now), cls(cur / target_now - 1), pct(cur / target_now - 1),
       pct(need_month, False) if need_month is not None else "—",
       progress * 100, progress * 100, ils(start), d0.strftime("%d/%m/%Y"), pf.get("usd_ils", 0)))

        # equity vs target path
        actual, path = [], []
        for h in hist:
            dd = (datetime.date.fromisoformat(h["date"]) - d0).days
            actual.append((dd, h["value_ils"]))
        for dd in range(0, total_days + 1, max(1, total_days // 60)):
            path.append((dd, start * mult ** (dd / total_days)))
        parts.append('<section><h2>התיק מול המסלול למיליון</h2>%s</section>' % line_chart(
            [("מסלול נדרש ל-%s" % ils(goal), "#f5b942", path, True), ("התיק בפועל", "#38d39f", actual, False)],
            log=True, fmt=lambda v: ils(v)))

        # holdings
        rows = []
        prices = pf.get("prices", {})
        rate = pf.get("usd_ils", 1)
        total_usd = hist[-1]["value_usd"]
        for sym, p in sorted(pf["positions"].items(), key=lambda kv: -kv[1]["shares"] * prices.get(kv[0], kv[1]["entry"])):
            px = prices.get(sym, p["entry"])
            val = p["shares"] * px
            rows.append("<tr><td><b>%s</b></td><td>%s</td><td>$%.2f</td><td>$%.2f</td><td class='%s'>%s</td><td>%s</td><td>%.1f%%</td><td>$%.2f</td></tr>" % (
                sym, p["entry_date"], p["entry"], px, cls(px / p["entry"] - 1), pct(px / p["entry"] - 1),
                ils(val * rate), val / total_usd * 100, p["peak"] * (1 - cfg["trail_stop_pct"])))
        rows.append("<tr class='cash'><td>מזומן</td><td></td><td></td><td></td><td></td><td>%s</td><td>%.1f%%</td><td></td></tr>" % (
            ils(pf["cash_usd"] * rate), pf["cash_usd"] / total_usd * 100))
        parts.append("""<section><h2>מה יש בתיק עכשיו</h2><div class="scroll"><table>
<tr><th>מניה</th><th>נקנתה</th><th>מחיר קנייה</th><th>מחיר עכשיו</th><th>רווח/הפסד</th><th>שווי</th><th>משקל</th><th>סטופ נגרר</th></tr>
%s</table></div></section>""" % "".join(rows))

        # ranking
        rk = pf.get("ranking") or []
        rows = []
        held = set(pf["positions"])
        for n, r in enumerate(rk[:20], 1):
            rows.append("<tr%s><td>%d</td><td><b>%s</b></td><td>%.3f</td><td class='%s'>%s</td><td class='%s'>%s</td><td class='%s'>%s</td><td>$%s מ'</td></tr>" % (
                " class='held'" if r["symbol"] in held else "", n, r["symbol"], r["score"],
                cls(r["r21"]), pct(r["r21"]), cls(r["r63"]), pct(r["r63"]), cls(r["r126"]), pct(r["r126"]),
                format(int(r["dollar_vol"] / 1e6), ",")))
        parts.append("""<section><h2>20 המניות החמות ביותר עכשיו</h2>
<p class="muted">ציון = 20%% תשואת חודש + 50%% תשואת 3 חודשים + 30%% תשואת חצי שנה, רק למניות מעל הממוצע של 50 יום. שורות מודגשות = בתיק.</p>
<div class="scroll"><table><tr><th>#</th><th>מניה</th><th>ציון</th><th>חודש</th><th>3 חודשים</th><th>חצי שנה</th><th>מחזור יומי</th></tr>%s</table></div></section>""" % "".join(rows))

        # trades
        rows = []
        for t in reversed(pf["trades"][-40:]):
            rows.append("<tr><td>%s</td><td class='%s'>%s</td><td><b>%s</b></td><td>%.4g</td><td>$%.2f</td><td>$%s</td><td>%s</td></tr>" % (
                t["date"], "up" if t["side"] == "BUY" else "down", "קנייה" if t["side"] == "BUY" else "מכירה",
                t["symbol"], t["shares"], t["price"], format(int(t["amount_usd"]), ","), html.escape(t["reason"])))
        parts.append("""<section><h2>פעולות אחרונות (%d סה"כ)</h2><div class="scroll"><table>
<tr><th>תאריך</th><th>פעולה</th><th>מניה</th><th>כמות</th><th>מחיר</th><th>סכום</th><th>סיבה</th></tr>%s</table></div></section>""" % (
            len(pf["trades"]), "".join(rows)))

    # ---------------------------------------------------------- backtest ---
    if bt:
        st = bt["stats"]
        names = {"strategy": "האסטרטגיה (10 החמות)", "SPY": "S&P 500 (SPY)", "QQQ": "נאסד\"ק 100 (QQQ)"}
        rows = []
        for k in ("strategy", "SPY", "QQQ"):
            s = st[k]
            rows.append("<tr><td><b>%s</b></td><td class='%s'>%s</td><td class='down'>%s</td><td class='up'>%s</td><td>%.0f%%</td><td><b>%.1f%%</b></td><td class='down'>%s</td><td class='%s'>%s</td></tr>" % (
                names[k], cls(s["median_6m"]), pct(s["median_6m"]), pct(s["worst_6m"]), pct(s["best_6m"]),
                s["share_losing_6m"] * 100, s["share_hit_goal"] * 100, pct(s["max_drawdown"]),
                cls(s["cagr"]), pct(s["cagr"])))
        curve = bt["curve"]
        ser = [(names[k], c, [(i, p[k]) for i, p in enumerate(curve)], False)
               for k, c in (("strategy", "#38d39f"), ("QQQ", "#7aa2ff"), ("SPY", "#a0a7b4"))]
        parts.append("""<section><h2>מכונת הזמן: אותם כללים בדיוק על 5 השנים האחרונות</h2>
<p class="muted">%s עד %s, בשקלים, %d עסקאות. כל שורה בודקת כל חצי שנה אפשרית בתקופה (%d חלונות).</p>
<div class="scroll"><table><tr><th></th><th>חצי שנה טיפוסית</th><th>חצי השנה הגרועה</th><th>חצי השנה הטובה</th><th>חצאי שנה בהפסד</th><th>הגיע לפי %.0f</th><th>ירידה מקסימלית</th><th>תשואה שנתית</th></tr>%s</table></div>
%s
<p class="warn">⚠️ רשימת המניות היא של היום, ורבות מהן ברשימה <b>בגלל</b> שכבר עלו מאוד (הטיית שורדים). לכן התוצאות כאן אופטימיות יותר מהמציאות.</p>
</section>""" % (bt["from"], bt["to"], bt["trades"], st["strategy"]["windows"], bt["goal_multiple"],
                 "".join(rows), line_chart(ser, log=True, fmt=lambda v: "x%.1f" % v)))

    parts.append("""<section class="muted small"><b>זה תיק דמו.</b> הבוט לא מחובר לשום חשבון ולא שולח פקודות אמיתיות.
הכללים: מחזיק את 10 המניות עם המומנטום החזק ביותר במשקל שווה, בודק מחדש כל %d ימי מסחר, מוכר מניה שיצאה מה-%d הראשונות
או שירדה %d%% מהשיא שלה מאז הקנייה, ומחשב עמלה של %.1f%% לכל פעולה. זה לא ייעוץ השקעות.
<br>עודכן: %s</section>""" % (cfg["rebalance_days"], cfg["keep_rank"], round(cfg["trail_stop_pct"] * 100),
                              cfg["fee_rate"] * 100, datetime.datetime.now(datetime.timezone.utc).strftime("%d/%m/%Y %H:%M UTC")))

    page = """<!DOCTYPE html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>מפלצת ההשקעות · תיק דמו</title>
<style>
:root{--bg:#0d1117;--card:#161b22;--line:#273040;--text:#e6edf3;--muted:#8b949e;--up:#38d39f;--down:#ff6b6b;--gold:#f5b942}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Arial,sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 40px}
h1{margin:0 0 4px;font-size:26px}h1 span{color:var(--gold)}h2{font-size:18px;margin:0 0 12px}
section{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin:14px 0}
.hero{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;background:none;border:0;padding:0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px}
.label{color:var(--muted);font-size:13px}.big{font-size:28px;font-weight:700;font-variant-numeric:tabular-nums}
.bar{height:10px;background:var(--line);border-radius:6px;overflow:hidden;margin-top:6px}.bar div{height:100%;background:linear-gradient(90deg,var(--up),var(--gold))}
.up{color:var(--up)}.down{color:var(--down)}.muted{color:var(--muted)}.small{font-size:13px}
.warn{background:#2a2112;border:1px solid #5a4417;border-radius:10px;padding:10px;color:#f3d08a}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{color:var(--muted);font-weight:500;font-size:13px}tr.held td{background:#12251d}tr.cash td{color:var(--muted)}
.scroll{overflow-x:auto}.chart{width:100%;height:auto;direction:ltr}.grid{stroke:var(--line)}
.axis{fill:var(--muted);font-size:11px;text-anchor:end}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--muted);margin-top:6px}.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-left:6px;vertical-align:-1px}
</style></head><body><main>
<h1>מפלצת ההשקעות <span>· תיק דמו</span></h1>
<p class="muted">10 המניות החמות ביותר, כסף וירטואלי, יעד: @GOAL@ תוך @MONTHS@ חודשים.</p>
@BODY@
</main></body></html>"""
    page = page.replace("@GOAL@", ils(cfg["goal_ils"])).replace("@MONTHS@", str(cfg["goal_months"])).replace("@BODY@", "".join(parts))
    path = os.path.join(core.HERE, "dashboard.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    print("wrote", path)


if __name__ == "__main__":
    build()
