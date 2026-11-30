#!/usr/bin/env python3
"""Check two dates of data/eur_14days.csv against the tables published on the NBP website
(XML files on static.nbp.pl that nbp.pl links as "Powyższa tabela w formacie .xml").

Default dates: the comparison date (last NBP date not later than the latest Tavex record)
and the date 5 publications earlier. Result is saved to data/nbp_site_check.json.
  python verify_nbp_site.py
  python verify_nbp_site.py --dates 2026-11-27 2026-11-20
"""
import argparse
import datetime as dt
import json
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from common import A_JSON, C_JSON, DATA_DIR, join_tables, load_json, tavex_log

XML = "https://static.nbp.pl/dane/kursy/xml/{t}{num}z{yymmdd}.xml"


def fetch_eur(table, no, date):
    num = no.split("/")[0]
    url = XML.format(t=table, num=num, yymmdd=date.replace("-", "")[2:])
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "eur-dashboard-skill"}),
                                    timeout=20) as r:
            root = ET.fromstring(r.read())
    except urllib.error.URLError as e:
        sys.exit(f"Error: cannot read {url} ({getattr(e, 'reason', e)}).")
    for poz in root.iter("pozycja"):
        if poz.findtext("kod_waluty") == "EUR":
            val = lambda tag: float(poz.findtext(tag).replace(",", "."))
            info = {"url": url, "table": root.findtext("numer_tabeli"), "published": root.findtext("data_publikacji")}
            if table == "a":
                info["mid"] = val("kurs_sredni")
            else:
                info.update(bid=val("kurs_kupna"), ask=val("kurs_sprzedazy"), quoted=root.findtext("data_notowania"))
            return info
    sys.exit(f"Error: EUR not found in {url}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dates", nargs="*", help="YYYY-MM-DD dates to check (default: two dates)")
    a = p.parse_args()
    rows = join_tables(load_json(A_JSON), load_json(C_JSON), 14)
    by = {r["date"]: r for r in rows}
    if a.dates:
        dates = a.dates
    else:
        log = tavex_log()
        last = log[-1]["date"] if log else rows[-1]["date"]
        idx = max(i for i, r in enumerate(rows) if r["date"] <= last) if any(r["date"] <= last for r in rows) else len(rows) - 1
        dates = [rows[idx]["date"], rows[max(0, idx - 5)]["date"]]

    results, ok_all = [], True
    for d in dates:
        if d not in by:
            sys.exit(f"Error: {d} is not among the 14 common NBP dates in the data.")
        r = by[d]
        sa, sc = fetch_eur("a", r["noA"], d), fetch_eur("c", r["noC"], d)
        checks = {"mid": (r["mid"], sa["mid"]), "bid": (r["bid"], sc["bid"]), "ask": (r["ask"], sc["ask"])}
        ok = all(abs(x - y) < 1e-9 for x, y in checks.values())
        ok_all &= ok
        results.append({"date": d, "ok": ok, "table_a": sa, "table_c": sc,
                        "dashboard": {"mid": r["mid"], "bid": r["bid"], "ask": r["ask"]}})
        line = ", ".join(f"{k} {x:.4f}{'' if abs(x - y) < 1e-9 else ' ≠ site ' + format(y, '.4f')}"
                         for k, (x, y) in checks.items())
        print(f"{'OK ' if ok else 'MISMATCH'} {d}: {sa['table']} and {sc['table']} (C quoted {sc['quoted']}) — {line}")
        print(f"     {sa['url']}\n     {sc['url']}")
    out = DATA_DIR / "nbp_site_check.json"
    out.write_text(json.dumps({"checked_at": dt.datetime.now().isoformat(timespec="minutes"), "all_ok": ok_all,
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(("All checked dates match the NBP website." if ok_all else "Some values differ — see above.")
          + f" Saved {out}")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
