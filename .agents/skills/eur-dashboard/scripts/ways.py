"""'Need złoty?' calculator: what each way of getting PLN costs in EUR.

The dashboard page has the same formulas in JavaScript (function ways() in assets/template.html);
tests check that both give the same numbers.
"""
import datetime as dt


def ny_time(utc):
    """New York local time without tz database (Windows Python may not have one)."""
    y = utc.year
    mar1 = dt.datetime(y, 3, 1)
    dst_start = mar1 + dt.timedelta(days=(6 - mar1.weekday()) % 7 + 7, hours=7)   # 2nd Sun of March, 02:00 EST
    nov1 = dt.datetime(y, 11, 1)
    dst_end = nov1 + dt.timedelta(days=(6 - nov1.weekday()) % 7, hours=6)          # 1st Sun of Nov, 02:00 EDT
    naive = utc.replace(tzinfo=None)
    return naive - dt.timedelta(hours=4 if dst_start <= naive < dst_end else 5)


def revolut_weekend(utc=None):
    """Revolut weekend fee window: Friday 17:00 to Sunday 18:00, New York time."""
    t = ny_time(utc or dt.datetime.now(dt.timezone.utc))
    wd, h = t.weekday(), t.hour + t.minute / 60
    return (wd == 4 and h >= 17) or wd == 5 or (wd == 6 and h < 18)


def tavex_tier(pln, tiers):
    """Pick the Tavex buy tier for the euros you hand over; tiers are [price, from_eur, to_eur]."""
    for price, lo, hi in tiers:
        eur = pln / price
        if hi == 0 or eur <= hi + 1:
            return price, eur
    price = tiers[-1][0]
    return price, pln / price


def _v(src, key="mid"):
    return src.get(key) if src else None


def ways(pln, live, fees, weekend=False, used=None):
    """Return a list of ways, cheapest first. Each: id, name, eur, detail, ok (usable), ref (reference only)."""
    used = {"rv_exchanged": 0, "rv_atm_count": 0, "rv_atm_eur": 0, **(used or {})}
    S = live.get("sources", {})
    ecb, rv = _v(S.get("ecb")), _v(S.get("revolut"))
    mc_src = S.get("mastercard") or {}
    mc = (mc_src.get("details") or {}).get("eur_per_pln") or (1 / ecb if ecb else None)
    mc_est = not (mc_src.get("details") or {}).get("eur_per_pln")
    sw, r, home = fees["swedbank"], fees["revolut"], fees["eur_cash_at_home"]
    op = float(fees.get("atm_operator_fee_pln", 0) or 0)
    out = []

    def revolut(amount_pln):
        base = amount_pln / rv
        wk = base * r["weekend_pct"] / 100 if weekend else 0
        left = max(0, r["exchange_limit_eur"] - used["rv_exchanged"])
        fu = max(0, base - left) * r["fair_usage_pct"] / 100
        return base, wk, fu

    if rv:
        base, wk, fu = revolut(pln)
        out.append(dict(id="rv-card", name="Revolut card, pay in złoty", eur=base + wk + fu,
                        detail=f"Revolut rate {rv:.4f}" + (f", weekend fee {r['weekend_pct']:g}%" if wk else "")
                        + (f", over monthly limit {r['fair_usage_pct']:g}%" if fu else "")))
        base, wk, fu = revolut(pln + op)
        if used["rv_atm_count"] >= r["atm_free_count"]:
            fee_base = base
        else:
            fee_base = max(0, base - max(0, r["atm_free_eur"] - used["rv_atm_eur"]))
        atm = max(r["atm_min_eur"], fee_base * r["atm_fee_pct"] / 100) if fee_base > 0 else 0
        out.append(dict(id="rv-atm", name="Revolut card, cash machine", eur=base + wk + fu + atm,
                        detail=f"Revolut rate {rv:.4f}" + (f", weekend fee {r['weekend_pct']:g}%" if wk else "")
                        + (f", ATM fee €{atm:.2f}" if atm else ", free ATM allowance")
                        + (f", ATM owner fee {op:g} PLN" if op else "")))
    if mc:
        base = pln * mc
        out.append(dict(id="sw-card", name="Swedbank card, pay in złoty", eur=base * (1 + sw["fx_fee_pct"] / 100),
                        detail=f"Mastercard rate {1 / mc:.4f}{' (estimated from ECB)' if mc_est else ''}, "
                               f"bank fee {sw['fx_fee_pct']:g}%"))
        base = (pln + op) * mc
        atm = max(sw["atm_min_eur"], base * sw["atm_pct"] / 100)
        out.append(dict(id="sw-atm", name="Swedbank card, cash machine",
                        eur=base * (1 + sw["fx_fee_pct"] / 100) + atm,
                        detail=f"Mastercard rate {1 / mc:.4f}, bank fee {sw['fx_fee_pct']:g}%, ATM fee €{atm:.2f}"
                               + (f", ATM owner fee {op:g} PLN" if op else "")))
    tv = S.get("tavex") or {}
    tiers = (tv.get("details") or {}).get("buy_tiers")
    if tiers:
        price, eur = tavex_tier(pln, tiers)
        h = max(home["min_eur"], eur * home["pct"] / 100) if home["pct"] > 0 else 0
        out.append(dict(id="tavex", name="Tavex, exchange euro cash", eur=eur + h,
                        detail=f"Tavex buys at {price:.4f}" + (f", getting the cash at home €{h:.2f}" if h else "")))
    ik = _v(S.get("internetowykantor"), "buy")
    if ik:
        out.append(dict(id="ik", name="internetowykantor.pl", eur=pln / ik, cond=True,
                        detail=f"buys at {ik:.4f}; only with a Polish bank account"))
    if ecb:
        out.append(dict(id="ecb", name="ECB reference rate", eur=pln / ecb, ref=True,
                        detail=f"{ecb:.4f}, official rate for comparison"))
    for w in out:
        w["vs_ecb_pct"] = (w["eur"] / (pln / ecb) - 1) * 100 if ecb else None
    return sorted(out, key=lambda w: w["eur"])
