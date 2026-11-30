#!/usr/bin/env python3
"""Download the last N NBP publications of tables A (mid) and C (bid/ask) for EUR,
join them by effectiveDate and save the last 14 common dates to data/eur_14days.csv.

Standard library only.
  python fetch_nbp.py                # download and save
  python fetch_nbp.py --from-cache   # rebuild the CSV from saved JSON without downloading
"""
import argparse
import csv
import json
import sys
import urllib.error
import urllib.request

from common import A_JSON, C_JSON, DATA_DIR, NBP_CSV, join_tables, load_json

URL = "https://api.nbp.pl/api/exchangerates/rates/{table}/{code}/last/{n}/?format=json"


def download(table, code, n):
    url = URL.format(table=table, code=code.lower(), n=n)
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "eur-dashboard-skill"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8")), url
    except urllib.error.HTTPError as e:
        sys.exit(f"Error: NBP API returned {e.code} for {url}")
    except urllib.error.URLError as e:
        sys.exit(f"Error: cannot reach api.nbp.pl ({e.reason}). Nothing was changed. "
                 f"Check the connection or run with --from-cache to use the saved data.")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--currency", default="EUR")
    p.add_argument("--last", type=int, default=20, help="publications to download per table")
    p.add_argument("--days", type=int, default=14, help="common dates to keep")
    p.add_argument("--from-cache", action="store_true")
    a = p.parse_args()

    DATA_DIR.mkdir(exist_ok=True)
    if a.from_cache:
        ta, tc = load_json(A_JSON), load_json(C_JSON)
        print(f"Using saved {A_JSON.name} and {C_JSON.name}")
    else:
        ta, ua = download("a", a.currency, a.last)
        tc, uc = download("c", a.currency, a.last)
        A_JSON.write_text(json.dumps(ta, ensure_ascii=False, indent=1), encoding="utf-8")
        C_JSON.write_text(json.dumps(tc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Downloaded {len(ta['rates'])} rows from {ua}")
        print(f"Downloaded {len(tc['rates'])} rows from {uc}")

    rows = join_tables(ta, tc, a.days)
    if not rows:
        sys.exit("Error: tables A and C have no common dates.")
    with NBP_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "mid", "bid", "ask"])
        for r in rows:
            w.writerow([r["date"], f"{r['mid']:.4f}", f"{r['bid']:.4f}", f"{r['ask']:.4f}"])

    a_dates = {r["effectiveDate"] for r in ta["rates"]}
    c_dates = {r["effectiveDate"] for r in tc["rates"]}
    only = sorted(a_dates ^ c_dates)
    spreads = [(r["ask"] / r["bid"] - 1) * 100 for r in rows]
    print(f"Saved {len(rows)} common dates to {NBP_CSV} ({rows[0]['date']} … {rows[-1]['date']})")
    print(f"Table C spread ask/bid: {min(spreads):.2f}–{max(spreads):.2f}% (expected ≈2%)")
    if only:
        print("Dates in only one table (left out): " + ", ".join(only))
    bad = [r["date"] for r in rows if not r["bid"] < r["ask"]]
    if bad:
        print("Warning: bid is not below ask on " + ", ".join(bad))


if __name__ == "__main__":
    main()
