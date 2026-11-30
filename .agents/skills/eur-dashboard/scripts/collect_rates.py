#!/usr/bin/env python3
"""Collect today's EUR/PLN rates from every source in one run.

Sources: Tavex (website, chosen branch), internetowykantor.pl, Revolut, Mastercard
(the rate Swedbank cards use) and the ECB reference rate. Each source is independent:
if one fails, the others are still saved and the failure is reported.

Writes:
  data/rates_history.csv  one row per source per run (kept forever, small)
  data/rates_latest.json  the latest values and the status of every source
  data/ecb_pln.json       ECB EUR/PLN for the last 30 publication days

  python collect_rates.py               # all sources
  python collect_rates.py --only tavex revolut
Standard library only. Settings: config/settings.json.
"""
import argparse
import csv
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from common import (DATA_DIR, HISTORY_CSV, HISTORY_FIELDS, LATEST_JSON, NBP_CSV, UA, load_config,
                    read_csv)

URLS = {
    "internetowykantor": "https://klient.internetowykantor.pl/api/public/marketBrief",
    "revolut": ("https://www.revolut.com/api/exchange/quote?amount=10000&country={country}&fromCurrency=EUR"
                "&isRecipientNotRegistered=false&isRecipientAmount=false&toCurrency=PLN"),
    "mastercard": ("https://www.mastercard.com/marketingservices/public/mccom-services/currency-conversions/"
                   "conversion-rates?exchange_date=0000-00-00&transaction_currency=PLN"
                   "&cardholder_billing_currency=EUR&bank_fee=0&transaction_amount=100"),
    "ecb": "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml",
}
ORDER = ["tavex", "internetowykantor", "revolut", "mastercard", "ecb"]


class SourceError(Exception):
    pass


def get(url, accept="*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
                                               "Accept-Language": "en-GB,en;q=0.9,pl;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise SourceError(f"HTTP {e.code} from {url.split('?')[0]}"
                          + (" — the site blocked the request" if e.code in (401, 403, 429) else ""))
    except urllib.error.URLError as e:
        raise SourceError(f"cannot reach {url.split('/')[2]} ({e.reason})")


def check_rate(name, *vals):
    for v in vals:
        if not (isinstance(v, (int, float)) and 2 < v < 10):
            raise SourceError(f"{name}: unexpected rate {v!r} — the page layout may have changed")


# ---------- parsers: bytes in, dict out (tested with saved answers in tests/fixtures) ----------

def parse_tavex(html, office_id):
    """Tavex embeds all branch prices as `var calculatorPriceList = JSON.parse("...")`."""
    text = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    m = re.search(r'calculatorPriceList\s*=\s*JSON\.parse\("((?:[^"\\]|\\.)*)"\)', text)
    if not m:
        raise SourceError("tavex: price list not found on the page — the page layout may have changed")
    data = json.loads(json.loads('"' + m.group(1) + '"'))
    eur = data.get("eur")
    if not eur:
        raise SourceError("tavex: no EUR in the price list")
    used = str(office_id) if str(office_id) in eur else "general"
    tiers = json.loads(eur[used])
    tier = lambda side: sorted(([float(t["price"]), float(t["quantityFrom"]), float(t["quantityTo"])]
                                for t in tiers[side]), key=lambda t: t[1])
    buy, sell = tier("buy"), tier("sell")
    check_rate("tavex", buy[0][0], sell[0][0])
    if not buy[0][0] < sell[0][0]:
        raise SourceError("tavex: buy rate is not below sell rate")
    return {"buy": buy[0][0], "sell": sell[0][0], "mid": None, "rate_date": "",
            "details": {"office": used, "office_found": used == str(office_id),
                        "buy_tiers": buy, "sell_tiers": sell, "tier_unit": "EUR",
                        "big": {"buy": buy[-1][0], "sell": sell[-1][0], "from_eur": buy[-1][1]}}}


def parse_internetowykantor(raw):
    for p in json.loads(raw):
        if p.get("pair") == "EUR_PLN":
            o = p["directExchangeOffers"]
            check_rate("internetowykantor", o["buyNow"], o["sellNow"])
            return {"buy": o["buyNow"], "sell": o["sellNow"], "mid": o.get("forexNow"),
                    "rate_date": p.get("ts", ""), "details": {"note": "online exchange, transfers only"}}
    raise SourceError("internetowykantor: EUR_PLN not in the answer")


def _find(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            r = _find(v, key)
            if r is not None:
                return r
    return None


def parse_revolut(raw, plan_id):
    j = json.loads(raw)
    rate = float(j["rate"]["rate"])
    check_rate("revolut", rate)
    plans = {p.get("id"): p for p in j.get("plans", [])}
    plan = plans.get(plan_id) or (j.get("plans") or [{}])[0]
    weekend = _find(plan.get("fees", {}).get("fxWeekend", {}), "percentage")
    weekend_pct = float(str(weekend).strip("%").replace(",", ".")) if weekend else 0.0
    ts = j["rate"].get("timestamp")
    when = dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc).isoformat(timespec="minutes") if ts else ""
    return {"buy": None, "sell": None, "mid": rate, "rate_date": when,
            "details": {"plan": plan.get("id", ""), "weekend_fee_pct_now": weekend_pct,
                        "rate_time_utc": when}}


def parse_mastercard(raw):
    d = json.loads(raw)["data"]
    eur_per_pln = float(d["conversionRate"])
    check_rate("mastercard", 1 / eur_per_pln)
    return {"buy": None, "sell": None, "mid": round(1 / eur_per_pln, 6), "rate_date": d.get("fxDate", ""),
            "details": {"eur_per_pln": eur_per_pln}}


def parse_ecb(raw):
    root = ET.fromstring(raw)
    days = []
    for cube in root.iter():
        if cube.get("time"):
            for c in cube:
                if c.get("currency") == "PLN":
                    days.append((cube.get("time"), float(c.get("rate"))))
    if not days:
        raise SourceError("ecb: no PLN rate in the file")
    days.sort()
    check_rate("ecb", days[-1][1])
    return {"buy": None, "sell": None, "mid": days[-1][1], "rate_date": days[-1][0],
            "details": {}, "series": days[-30:]}


def fetch(name, settings):
    if name == "tavex":
        t = settings.get("tavex", {})
        return parse_tavex(get(t.get("page", "https://tavex.pl/kantor-warszawa-centrum/"), "text/html"),
                           t.get("office_id", "general"))
    if name == "internetowykantor":
        return parse_internetowykantor(get(URLS[name], "application/json"))
    if name == "revolut":
        r = settings.get("revolut", {})
        return parse_revolut(get(URLS[name].format(country=r.get("country", "LT")), "application/json"),
                             r.get("plan_id", "STANDARD_LT"))
    if name == "mastercard":
        return parse_mastercard(get(URLS[name], "application/json"))
    if name == "ecb":
        return parse_ecb(get(URLS[name], "application/xml"))
    raise SourceError(f"unknown source {name}")


def nbp_latest():
    rows = read_csv(NBP_CSV, ["date", "mid", "bid", "ask"])
    if not rows:
        return {"ok": False, "error": "no NBP data yet — run fetch_nbp.py"}
    r = rows[-1]
    return {"ok": True, "buy": float(r["bid"]), "sell": float(r["ask"]), "mid": float(r["mid"]),
            "rate_date": r["date"], "details": {}}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--only", nargs="*", choices=ORDER)
    a = p.parse_args()
    settings = load_config("settings", {}) or {}
    names = a.only or ORDER
    now = dt.datetime.now().astimezone().isoformat(timespec="minutes")
    DATA_DIR.mkdir(exist_ok=True)

    prev = json.loads(LATEST_JSON.read_text(encoding="utf-8")) if LATEST_JSON.exists() else {}
    latest = {"collected_at": now, "sources": dict(prev.get("sources", {}))}
    rows = []
    for name in names:
        try:
            res = fetch(name, settings)
        except (SourceError, ValueError, KeyError, TypeError, ET.ParseError) as e:
            msg = str(e) if isinstance(e, SourceError) else f"{name}: unexpected answer ({type(e).__name__}: {e})"
            old = latest["sources"].get(name, {})
            latest["sources"][name] = {**({k: v for k, v in old.items() if k != "error"} if old.get("ok") else {}),
                                       "ok": False, "error": msg, "failed_at": now}
            print(f"FAILED  {name}: {msg}")
            continue
        series = res.pop("series", None)
        if series:
            (DATA_DIR / "ecb_pln.json").write_text(json.dumps(series), encoding="utf-8")
        latest["sources"][name] = {"ok": True, "at": now, **res}
        rows.append({"collected_at": now, "source": name,
                     **{k: ("" if res[k] is None else res[k]) for k in ("buy", "sell", "mid", "rate_date")},
                     "details": json.dumps(res["details"], ensure_ascii=False, separators=(",", ":"))})
        vals = ", ".join(f"{k} {res[k]:.4f}" for k in ("buy", "sell", "mid") if res[k] is not None)
        print(f"OK      {name}: {vals}" + (f" ({res['rate_date']})" if res["rate_date"] else ""))
    latest["sources"]["nbp"] = nbp_latest()

    new_file = not HISTORY_CSV.exists()
    with HISTORY_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        if new_file:
            w.writeheader()
        w.writerows(rows)
    LATEST_JSON.write_text(json.dumps(latest, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = [n for n in names if not latest["sources"][n]["ok"]]
    print(f"Saved {len(rows)} of {len(names)} sources to {HISTORY_CSV.name}"
          + (f"; failed: {', '.join(failed)} (last good values kept for the page)" if failed else ""))
    sys.exit(0 if rows else 1)


if __name__ == "__main__":
    main()
