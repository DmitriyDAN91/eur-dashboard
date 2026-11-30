"""Shared helpers for the eur-dashboard skill. Standard library only."""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

# Print UTF-8 (ż, ≠, …) even when Windows redirects output to a pipe
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SKILL_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = SKILL_DIR.parent.parent.parent          # <project>/.agents/skills/eur-dashboard -> <project>
DATA_DIR = PROJECT_DIR / "data"
ASSETS_DIR = SKILL_DIR / "assets"

A_JSON = DATA_DIR / "nbp_a_last20.json"
C_JSON = DATA_DIR / "nbp_c_last20.json"
NBP_CSV = DATA_DIR / "eur_14days.csv"
TAVEX_CSV = DATA_DIR / "tavex_log.csv"
OTHER_CSV = DATA_DIR / "other_sources.csv"
CONFIG_DIR = PROJECT_DIR / "config"
HISTORY_CSV = DATA_DIR / "rates_history.csv"
LATEST_JSON = DATA_DIR / "rates_latest.json"
ALERTS_STATUS = DATA_DIR / "alerts_status.json"
ALERTS_STATE = DATA_DIR / "alerts_state.json"
HISTORY_FIELDS = ["collected_at", "source", "buy", "sell", "mid", "rate_date", "details"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
TAVEX_FIELDS = ["date", "time", "branch", "tier", "skup", "sprzedaz", "source"]
OTHER_FIELDS = ["name", "kind", "date", "time", "buy", "sell", "source"]
TIERS = ("retail", "above 4000 PLN")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def join_tables(a, c, days=14):
    """Join NBP tables A and C by effectiveDate; keep the last `days` common dates."""
    a_by = {r["effectiveDate"]: r for r in a["rates"]}
    c_by = {r["effectiveDate"]: r for r in c["rates"]}
    common = sorted(set(a_by) & set(c_by))[-days:]
    return [dict(date=d, noA=a_by[d]["no"], mid=a_by[d]["mid"], noC=c_by[d]["no"],
                 bid=c_by[d]["bid"], ask=c_by[d]["ask"]) for d in common]


def read_csv(path, fields):
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    missing = [x for x in fields if rows and x not in rows[0]]
    if missing:
        raise SystemExit(f"{path}: missing columns {missing}")
    return rows


def tavex_log():
    out = []
    for r in read_csv(TAVEX_CSV, TAVEX_FIELDS):
        out.append(dict(date=r["date"], time=r["time"], branch=r["branch"], tier=r["tier"],
                        skup=float(r["skup"]), sprzedaz=float(r["sprzedaz"]), source=r.get("source", "")))
    return sorted(out, key=lambda r: (r["date"], r["time"]))


def other_sources():
    return [dict(name=r["name"], kind=r["kind"], date=r["date"], time=r["time"],
                 buy=float(r["buy"]), sell=float(r["sell"]), source=r.get("source", ""))
            for r in read_csv(OTHER_CSV, OTHER_FIELDS)]


def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return dt.date(year, month, day)


def polish_holidays(years):
    """Public holidays in Poland (no NBP publication on these days)."""
    out = {}
    for y in years:
        e = _easter(y)
        fixed = {(1, 1): "New Year's Day", (1, 6): "Epiphany", (5, 1): "Labour Day", (5, 3): "Constitution Day",
                 (8, 15): "Assumption Day", (11, 1): "All Saints' Day", (11, 11): "Independence Day",
                 (12, 25): "Christmas Day", (12, 26): "Second Day of Christmas"}
        if y >= 2025:
            fixed[(12, 24)] = "Christmas Eve"
        for (m, d), name in fixed.items():
            out[dt.date(y, m, d).isoformat()] = name
        out[e.isoformat()] = "Easter Sunday"
        out[(e + dt.timedelta(days=1)).isoformat()] = "Easter Monday"
        out[(e + dt.timedelta(days=49)).isoformat()] = "Pentecost"
        out[(e + dt.timedelta(days=60)).isoformat()] = "Corpus Christi"
    return dict(sorted(out.items()))


def load_config(name, default=None):
    """Read config/<name>.json; return `default` if the file is missing."""
    path = CONFIG_DIR / f"{name}.json"
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"config/{name}.json is not valid JSON (line {e.lineno}): {e.msg}")


def read_history():
    """Rows of data/rates_history.csv with numbers converted; empty list if there is no file."""
    out = []
    for r in read_csv(HISTORY_CSV, HISTORY_FIELDS):
        row = dict(r)
        for k in ("buy", "sell", "mid"):
            row[k] = float(r[k]) if r[k] else None
        row["details"] = json.loads(r["details"]) if r["details"] else {}
        out.append(row)
    return out
