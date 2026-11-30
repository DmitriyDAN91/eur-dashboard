#!/usr/bin/env python3
"""NBP table A rate for a date, optional PLN conversion, or a whole purchases CSV.

Standard library only.

Examples:
  python nbp_rate.py --date 2026-09-04 --currency USD
  python nbp_rate.py --date 2026-09-04 --currency USD --amount-pln 371.45
  python nbp_rate.py --csv purchases.csv --currency USD
"""
import argparse
import csv
import datetime as dt
import json
import sys
import urllib.error
import urllib.request
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

for _s in (sys.stdout, sys.stderr):  # UTF-8 output on Windows pipes
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

API = "https://api.nbp.pl/api/exchangerates/rates/a/{code}/{date}/?format=json"
API_RANGE = "https://api.nbp.pl/api/exchangerates/rates/a/{code}/{start}/{end}/?format=json"
LOOKBACK_DAYS = 14  # how far back to look for the last published rate (weekends, holidays)


class NbpError(Exception):
    pass


def _get_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "nbp-rate-skill"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code == 400:
            raise NbpError(f"NBP API rejected the request (400). Check the currency code and the date. URL: {url}")
        raise NbpError(f"NBP API error {e.code}. URL: {url}")
    except urllib.error.URLError as e:
        raise NbpError(f"Cannot reach api.nbp.pl ({e.reason}). Check the internet connection.")


def get_rate(code, date):
    """Return the table A rate for `date`, or the last earlier publication if there is none that day."""
    code = code.upper()
    d = dt.date.fromisoformat(date) if isinstance(date, str) else date
    if d > dt.date.today():
        raise NbpError(f"{d} is in the future — NBP has no rate for it yet.")
    url = API.format(code=code.lower(), date=d.isoformat())
    data = _get_json(url)
    if data is None:
        start = d - dt.timedelta(days=LOOKBACK_DAYS)
        url = API_RANGE.format(code=code.lower(), start=start.isoformat(), end=d.isoformat())
        data = _get_json(url)
        if not data or not data.get("rates"):
            raise NbpError(f"No NBP table A rate for {code} on {d} or in the {LOOKBACK_DAYS} days before. "
                           f"Check the currency code.")
    r = data["rates"][-1]
    return {
        "currency": data.get("code", code),
        "currency_name": data.get("currency", ""),
        "requested_date": d.isoformat(),
        "rate_date": r["effectiveDate"],
        "table": r["no"],
        "mid": r["mid"],
        "fallback": r["effectiveDate"] != d.isoformat(),
        "rate_url": API.format(code=code.lower(), date=r["effectiveDate"]),
    }


def money(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def single(args):
    rate = get_rate(args.currency, args.date)
    out = dict(rate)
    lines = [f"1 {rate['currency']} = {rate['mid']:.4f} PLN (NBP {rate['table']}, rate date {rate['rate_date']})"]
    if rate["fallback"]:
        lines.append(f"No NBP publication on {rate['requested_date']}; used the last earlier rate from {rate['rate_date']}.")
    if args.amount_pln is not None:
        amount = money(args.amount_pln)
        converted = money(amount / Decimal(str(rate["mid"])))
        out.update(amount_pln=float(amount), amount=float(converted))
        lines.append(f"{amount} PLN / {rate['mid']:.4f} = {converted} {rate['currency']}")
    lines.append(f"Source: {rate['rate_url']}")
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(lines))
    print(f"Saved: {args.out}")


def process_csv(args):
    src = Path(args.csv)
    if not src.exists():
        raise NbpError(f"File not found: {src}")
    cur = args.currency.upper()
    suf = cur.lower()
    out_csv = Path(args.out_csv or src.with_name(f"{src.stem}_{suf}.csv"))
    rates_json = Path(args.rates_json or src.with_name("rates.json"))
    with src.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=",")
        fields = reader.fieldnames or []
        rows = list(reader)
    for need in ("purchase_date", "amount_pln"):
        if need not in fields:
            raise NbpError(f"Column '{need}' is missing in {src}. Found: {', '.join(fields)}")
    cache, total_pln, total_cur = {}, Decimal("0"), Decimal("0")
    new_cols = [f"amount_{suf}", f"rate_pln_per_{suf}", "rate_date", "rate_url"]
    for row in rows:
        day = row["purchase_date"].strip()
        if day not in cache:
            cache[day] = get_rate(cur, day)
        rate = cache[day]
        pln = money(row["amount_pln"].replace(",", "."))
        val = money(pln / Decimal(str(rate["mid"])))
        total_pln += pln
        total_cur += val
        row.update({f"amount_{suf}": f"{val}", f"rate_pln_per_{suf}": f"{rate['mid']:.4f}",
                    "rate_date": rate["rate_date"], "rate_url": rate["rate_url"]})
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields + new_cols)
        w.writeheader()
        w.writerows(rows)
    used = sorted({(r["rate_date"], r["table"], r["mid"], r["rate_url"]) for r in cache.values()})
    rates_json.write_text(json.dumps({
        "currency": cur, "source": "NBP API, table A",
        "rates": [{"rate_date": d, "table": t, "mid": m, "rate_url": u} for d, t, m, u in used],
        "requested_dates": {k: v["rate_date"] for k, v in sorted(cache.items())},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    fallbacks = [k for k, v in sorted(cache.items()) if v["fallback"]]
    print(f"Rows: {len(rows)}, columns kept: {len(fields)}, added: {', '.join(new_cols)}")
    print(f"Total: {total_pln} PLN = {total_cur} {cur} (sum of rounded rows)")
    if fallbacks:
        print("No NBP publication on " + ", ".join(fallbacks) + " — used the last earlier rate (see rate_date).")
    print(f"Saved: {out_csv} and {rates_json}. Source file {src} was not changed.")


def main():
    p = argparse.ArgumentParser(description="NBP table A rate and PLN conversion")
    p.add_argument("--currency", required=True, help="ISO code, e.g. USD, EUR")
    p.add_argument("--date", help="YYYY-MM-DD")
    p.add_argument("--amount-pln", type=float, help="amount in PLN to convert")
    p.add_argument("--out", default="rate.json")
    p.add_argument("--csv", help="purchases CSV to convert (purchase_date, amount_pln)")
    p.add_argument("--out-csv")
    p.add_argument("--rates-json")
    args = p.parse_args()
    try:
        if args.csv:
            process_csv(args)
        elif args.date:
            dt.date.fromisoformat(args.date)
            single(args)
        else:
            p.error("give --date (one rate) or --csv (a file)")
    except ValueError as e:
        print(f"Error: wrong date format, use YYYY-MM-DD ({e}).", file=sys.stderr)
        sys.exit(2)
    except NbpError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
