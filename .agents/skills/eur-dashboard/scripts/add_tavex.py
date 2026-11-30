#!/usr/bin/env python3
"""Add Tavex quotes to data/tavex_log.csv after basic checks.

One record:
  python add_tavex.py --date 2026-11-29 --time 13:11 --branch "Warszawa Centrum" \
      --tier retail --skup 4.37 --sprzedaz 4.56
Records downloaded from the dashboard ("Download notes (CSV)"), duplicates skipped:
  python add_tavex.py --import tavex_log.csv
"""
import argparse
import csv
import datetime as dt
import sys

from common import DATA_DIR, TAVEX_CSV, TAVEX_FIELDS, TIERS, read_csv


def check(r):
    """Return an error message for a bad record, or None."""
    try:
        dt.date.fromisoformat(r["date"])
        dt.datetime.strptime(r["time"], "%H:%M")
    except ValueError:
        return "use date YYYY-MM-DD and time HH:MM"
    if r["tier"] not in TIERS:
        return f"tier must be one of {', '.join(TIERS)}"
    try:
        skup, sell = float(r["skup"]), float(r["sprzedaz"])
    except ValueError:
        return "rates must be numbers"
    if not (skup > 0 and sell > 0):
        return "both rates must be positive"
    if skup >= sell:
        return "Skup (buy) must be lower than Sprzedaż (sell) — check that the numbers are not swapped"
    if sell / skup - 1 > 0.10:
        return "the gap between buy and sell is over 10% — check the numbers"
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--import", dest="import_csv", help="CSV downloaded from the dashboard")
    p.add_argument("--date", help="YYYY-MM-DD")
    p.add_argument("--time", help="HH:MM")
    p.add_argument("--branch")
    p.add_argument("--tier", choices=TIERS)
    p.add_argument("--skup", type=float, help="Tavex buys EUR at (PLN)")
    p.add_argument("--sprzedaz", type=float, help="Tavex sells EUR at (PLN)")
    p.add_argument("--source", default="noted at the branch")
    a = p.parse_args()

    if a.import_csv:
        new = read_csv(a.import_csv, TAVEX_FIELDS)
    else:
        missing = [k for k in ("date", "time", "branch", "tier", "skup", "sprzedaz") if getattr(a, k) is None]
        if missing:
            p.error("missing " + ", ".join("--" + m for m in missing) + " (or use --import FILE)")
        new = [dict(date=a.date, time=a.time, branch=a.branch, tier=a.tier,
                    skup=a.skup, sprzedaz=a.sprzedaz, source=a.source)]

    rows = read_csv(TAVEX_CSV, TAVEX_FIELDS)
    seen = {(r["date"], r["time"], r["tier"]) for r in rows}
    to_add, skipped = [], []
    for i, r in enumerate(new, 1):
        err = check(r)
        if err:
            where = f"row {i} of {a.import_csv}" if a.import_csv else "record"
            sys.exit(f"Error in {where} ({r.get('date')} {r.get('time')}): {err}. Nothing was added.")
        key = (r["date"], r["time"], r["tier"])
        if key in seen:
            skipped.append(key)
            continue
        seen.add(key)
        to_add.append(dict(date=r["date"], time=r["time"], branch=r["branch"], tier=r["tier"],
                           skup=f"{float(r['skup']):.4f}", sprzedaz=f"{float(r['sprzedaz']):.4f}",
                           source=r.get("source") or "noted at the branch"))
    if not a.import_csv and skipped:
        sys.exit(f"Error: {TAVEX_CSV.name} already has a record for {a.date} {a.time} ({a.tier}).")

    DATA_DIR.mkdir(exist_ok=True)
    new_file = not TAVEX_CSV.exists()
    with TAVEX_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TAVEX_FIELDS)
        if new_file:
            w.writeheader()
        w.writerows(to_add)
    for r in to_add:
        s, b = float(r["skup"]), float(r["sprzedaz"])
        print(f"Added: {r['date']} {r['time']}, {r['branch']}, {r['tier']}: Skup {s:.4f}, Sprzedaż {b:.4f} "
              f"(spread {(b / s - 1) * 100:.2f}%)")
    if skipped:
        print(f"Skipped {len(skipped)} record(s) already in the log.")
    print(f"{TAVEX_CSV}: {len(rows) + len(to_add)} record(s)")


if __name__ == "__main__":
    main()
