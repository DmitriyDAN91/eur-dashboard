#!/usr/bin/env python3
"""Check the rules in config/alerts.json against data/rates_latest.json and show a Windows
notification for every rule that is met (at most once a day per rule).

  python check_alerts.py           # check and notify
  python check_alerts.py --test    # show a test notification
  python check_alerts.py --quiet   # check and save the status without notifications
  python check_alerts.py --import FILE   # take alert rules from a file saved by the dashboard

Alerts edited on the dashboard's Alerts page are saved as eur_alerts.json in Downloads.
Each run first looks there: a file newer than config/alerts.json is checked and copied in.

Writes data/alerts_status.json (read by the dashboard) and data/alerts_state.json
(when each rule last notified). Standard library only.
"""
import argparse
import datetime as dt
import json
import operator
import os
import platform
import subprocess
import sys

from pathlib import Path

from common import ALERTS_STATE, ALERTS_STATUS, CONFIG_DIR, LATEST_JSON, load_config

OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$t.Item(0).AppendChild($x.CreateTextNode($env:EUR_TITLE)) > $null
$t.Item(1).AppendChild($x.CreateTextNode($env:EUR_BODY)) > $null
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:EUR_APP).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


SOURCES = {"tavex", "internetowykantor", "revolut", "mastercard", "ecb", "nbp"}
FIELDS = {"buy", "sell", "mid"}


def downloads_dir():
    """The user's Downloads folder (Windows may move it, e.g. into OneDrive)."""
    if os.environ.get("EUR_DOWNLOADS"):
        return Path(os.environ["EUR_DOWNLOADS"])
    if platform.system() == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]))
        except OSError:
            pass
    return Path.home() / "Downloads"


def clean_rules(data):
    """Check rules from a saved file; return them in config form or raise ValueError."""
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        raise ValueError("no list of rules in the file")
    out, ids = [], set()
    for n, r in enumerate(rules, 1):
        try:
            src, field, op, value = r["source"], r["field"], r.get("op", ">="), float(r["value"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"rule {n} needs source, field and a number in value")
        if src not in SOURCES or field not in FIELDS or op not in OPS or not 2 < value < 10:
            raise ValueError(f"rule {n} has an unknown source/field/op or a rate outside 2–10")
        rid = str(r.get("id") or f"{src}-{field}-{n}")
        while rid in ids:
            rid += "-2"
        ids.add(rid)
        out.append({"id": rid, "label": str(r.get("label") or f"{src} {field} {op} {value:.4f}"),
                    "source": src, "field": field, "op": op, "value": round(value, 4)})
    return out


def import_rules(path=None):
    """Copy rules from `path`, or from the newest eur_alerts*.json in Downloads if it is newer than
    config/alerts.json. Returns a message, or None if there was nothing new."""
    cfg = CONFIG_DIR / "alerts.json"
    if path is None:
        folder = downloads_dir()
        files = sorted(folder.glob("eur_alerts*.json"), key=lambda f: f.stat().st_mtime) if folder.is_dir() else []
        if not files or (cfg.exists() and cfg.stat().st_mtime >= files[-1].stat().st_mtime):
            return None
        path = files[-1]
    path = Path(path)
    try:
        rules = clean_rules(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, json.JSONDecodeError, ValueError) as e:
        return f"Skipped {path.name}: {e}. The alerts in config/alerts.json stay as they were."
    old = load_config("alerts", {}) or {}
    cfg.write_text(json.dumps({"_help": old.get("_help", ""), "rules": rules}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    return f"Took {len(rules)} alert rule(s) from {path} into config/alerts.json."


def notify(title, body):
    """Windows toast via PowerShell. Returns True if shown; prints the text in any case."""
    print(f"ALERT  {title}: {body}")
    if platform.system() != "Windows":
        return False
    import os
    env = dict(os.environ, EUR_TITLE=title, EUR_BODY=body, EUR_APP=APP_ID)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS], env=env,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"       (notification not shown: {e})")
        return False
    if r.returncode != 0:
        print(f"       (notification not shown: {r.stderr.strip()[:200]})")
    return r.returncode == 0


def evaluate(rules, latest):
    out = []
    for rule in rules:
        src = latest.get("sources", {}).get(rule["source"], {})
        cur = src.get(rule["field"])
        op = OPS.get(rule.get("op", ">="))
        if op is None:
            raise SystemExit(f"config/alerts.json: rule {rule.get('id')} has unknown op {rule.get('op')!r}; "
                             f"use one of {', '.join(OPS)}")
        out.append({"id": rule["id"], "label": rule["label"], "source": rule["source"], "field": rule["field"],
                    "op": rule.get("op", ">="), "target": rule["value"], "current": cur,
                    "fresh": bool(src.get("ok")), "met": cur is not None and bool(src.get("ok"))
                    and op(cur, rule["value"])})
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--import", dest="import_file", help="alert rules saved by the dashboard")
    a = p.parse_args()
    if a.test:
        ok = notify("EUR dashboard", "Test notification: alerts will look like this.")
        print("Shown." if ok else "Could not show a Windows notification here; alerts will be printed and "
                                  "shown on the dashboard instead.")
        return

    msg = import_rules(a.import_file)
    if msg:
        print(msg)
    rules = (load_config("alerts", {}) or {}).get("rules", [])
    if not LATEST_JSON.exists():
        sys.exit("No collected rates yet. Run collect_rates.py first.")
    latest = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
    state = json.loads(ALERTS_STATE.read_text(encoding="utf-8")) if ALERTS_STATE.exists() else {}
    today = dt.date.today().isoformat()
    status = evaluate(rules, latest)
    for s in status:
        s["last_notified"] = state.get(s["id"])
        if s["met"] and state.get(s["id"], "")[:10] != today and not a.quiet:
            notify("EUR rate alert", f"{s['label']}. Now {s['current']:.4f}.")
            state[s["id"]] = dt.datetime.now().isoformat(timespec="minutes")
            s["last_notified"] = state[s["id"]]
        elif s["met"]:
            print(f"met      {s['label']} (now {s['current']:.4f}; already notified today or --quiet)")
        else:
            print(f"not met  {s['label']} (now {s['current'] if s['current'] is not None else 'no data'})")
    ALERTS_STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    ALERTS_STATUS.write_text(json.dumps({"checked_at": dt.datetime.now().astimezone().isoformat(timespec="minutes"),
                                         "rules": status}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{sum(s['met'] for s in status)} of {len(status)} alert rule(s) met.")


if __name__ == "__main__":
    main()
