#!/usr/bin/env python3
"""Build eur_dashboard.html from data/, config/ and assets/.

Inputs: NBP JSON (fetch_nbp.py), Tavex notes (add_tavex.py), rates collected by
collect_rates.py, fees (config/fees.json), alert status (check_alerts.py), other sources.
The page is a single self-contained file: data, styles, fonts and scripts are embedded,
so it opens without internet. Standard library only.
  python build_dashboard.py [--days 14] [--out eur_dashboard.html] [--need 500]
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from check_alerts import evaluate
from common import (A_JSON, ALERTS_STATUS, ASSETS_DIR, C_JSON, DATA_DIR, LATEST_JSON, PROJECT_DIR, join_tables,
                    load_config, load_json, other_sources, polish_holidays, read_history, tavex_log)
from ways import revolut_weekend, ways

AUTO_DAYS = 30   # days of automatically collected Tavex rates shown on the page


def auto_tavex(history, branch):
    """Latest automatic Tavex reading per day → two records (rate above 4000 PLN first, then standard)."""
    last = {}
    for r in history:
        if r["source"] == "tavex":
            last[r["collected_at"][:10]] = r
    out = []
    for day in sorted(last)[-AUTO_DAYS:]:
        r = last[day]
        d, t = r["details"], r["collected_at"][11:16]
        src = "tavex.pl website, collected automatically"
        if d.get("big") and (d["big"]["buy"], d["big"]["sell"]) != (r["buy"], r["sell"]):
            out.append(dict(date=day, time=t, branch=branch, tier="above 4000 PLN", skup=d["big"]["buy"],
                            sprzedaz=d["big"]["sell"], source=src, auto=True))
        out.append(dict(date=day, time=t, branch=branch, tier="retail", skup=r["buy"], sprzedaz=r["sell"],
                        source=src, auto=True))
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--out", default=str(PROJECT_DIR / "eur_dashboard.html"))
    p.add_argument("--need", type=float, default=500, help="PLN amount for the printed summary")
    a = p.parse_args()

    if not (A_JSON.exists() and C_JSON.exists()):
        sys.exit("Error: no NBP data yet. Run fetch_nbp.py first.")
    nbp = join_tables(load_json(A_JSON), load_json(C_JSON), a.days)
    settings = load_config("settings", {}) or {}
    branch = settings.get("tavex", {}).get("office_name", "Tavex")
    live = json.loads(LATEST_JSON.read_text(encoding="utf-8")) if LATEST_JSON.exists() else None
    log = sorted(tavex_log() + auto_tavex(read_history(), branch), key=lambda r: (r["date"], r["time"]))
    if not log:
        sys.exit("Error: no Tavex rates yet. Run collect_rates.py or add one with add_tavex.py.")
    other = other_sources()
    ik = (live or {}).get("sources", {}).get("internetowykantor") or {}
    if ik.get("buy"):
        at = ik.get("at") or live["collected_at"]
        other = [o for o in other if o["name"] != "internetowykantor.pl"] + [dict(
            name="internetowykantor.pl", kind="Online exchange, transfer only", date=at[:10], time=at[11:16],
            buy=ik["buy"], sell=ik["sell"], source="klient.internetowykantor.pl, collected automatically")]
    fees = load_config("fees")
    if not fees:
        sys.exit("Error: config/fees.json is missing.")
    rules = (load_config("alerts", {}) or {}).get("rules", [])
    if ALERTS_STATUS.exists():
        alerts = json.loads(ALERTS_STATUS.read_text(encoding="utf-8"))
    else:
        alerts = {"checked_at": None, "rules": evaluate(rules, live) if live else []}
    ecb_path = DATA_DIR / "ecb_pln.json"
    ecb = json.loads(ecb_path.read_text(encoding="utf-8")) if ecb_path.exists() else []
    years = sorted({int(r["date"][:4]) for r in nbp} | {int(r["date"][:4]) for r in log})
    holidays = polish_holidays(list(range(years[0], years[-1] + 2)))

    J = lambda x: json.dumps(x, ensure_ascii=False)
    html = (ASSETS_DIR / "template.html").read_text(encoding="utf-8")
    fonts = (ASSETS_DIR / "fonts.css").read_text(encoding="utf-8")
    built = dt.datetime.now().strftime("%d %b %Y, %H:%M")
    meta = {"schedule_time": settings.get("schedule_time", ""), "branch": branch}
    for key, val in {"__FONTS__": fonts, "__NBP__": J(nbp), "__TAVEX__": J(log), "__OTHER__": J(other),
                     "__HOLIDAYS__": J(holidays), "__LIVE__": J(live), "__FEES__": J(fees),
                     "__ALERTS__": J(alerts), "__ECB__": J(ecb), "__META__": J(meta), "__BUILT__": built}.items():
        if key not in html:
            sys.exit(f"Error: placeholder {key} not found in template.html")
        html = html.replace(key, val)
    out = Path(a.out) if Path(a.out).is_absolute() else PROJECT_DIR / a.out
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)

    cur = log[-1]
    cmp_ = next((r for r in reversed(nbp) if r["date"] <= cur["date"]), None)
    print(f"Built {out} ({len(html) // 1024} KB): {len(nbp)} NBP dates {nbp[0]['date']} … {nbp[-1]['date']}, "
          f"{len(log)} Tavex record(s), {len(other)} other source(s)")
    print(f"Latest Tavex: {cur['date']} {cur['time']}, {cur['branch']} ({cur['tier']}): "
          f"Skup {cur['skup']:.4f}, Sprzedaż {cur['sprzedaz']:.4f}")
    if cmp_:
        gap = (dt.date.fromisoformat(cur["date"]) - dt.date.fromisoformat(cmp_["date"])).days
        print(f"NBP comparison date: {cmp_['date']} ({cmp_['noA']}, {cmp_['noC']}), {gap} day(s) before the Tavex record")
        print(f"Cards: mid {cmp_['mid']:.4f} | ask {cmp_['ask']:.4f} | Sprzedaż {cur['sprzedaz']:.4f} | "
              f"Sprzedaż/ask − 1 = {(cur['sprzedaz'] / cmp_['ask'] - 1) * 100:+.2f}%")
    else:
        print("No NBP date on or before the Tavex record — the page explains that there is nothing to compare.")
    if live:
        wk = revolut_weekend()
        print(f"Need {a.need:g} PLN ({'weekend' if wk else 'weekday'} for Revolut), rates collected {live['collected_at']}:")
        for w in ways(a.need, live, fees, weekend=wk):
            tag = " (reference)" if w.get("ref") else " (needs a Polish account)" if w.get("cond") else ""
            print(f"  €{w['eur']:8.2f}  {w['vs_ecb_pct']:+5.2f}% vs ECB  {w['name']}{tag}")
        bad = [n for n, s in live["sources"].items() if not s.get("ok")]
        if bad:
            print("Sources that failed on the last run (older values used if available): " + ", ".join(bad))
    met = [r for r in alerts.get("rules", []) if r.get("met")]
    if met:
        print("Alerts met: " + "; ".join(r["label"] for r in met))


if __name__ == "__main__":
    main()
