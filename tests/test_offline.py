"""Offline tests for both skills: the network is replaced with saved NBP answers.

  python -m unittest discover -s tests -v

Each test works on a temporary copy of the project with the frozen data/ and config/ from
tests/fixtures/project, so the real data/ is never read or changed.
"""
import contextlib
import importlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
SCRIPTS = ROOT / ".agents/skills/eur-dashboard/scripts"
# Some tools live only on the computer, not in the GitHub copy: their tests are skipped there.
def on_computer(path):
    return unittest.skipUnless(path.exists(), f"{path.name} is only in the project folder on the computer")


def fake_urlopen(routes):
    """Return a urlopen replacement that answers from `routes` {url: bytes}; anything else is 404."""
    def _open(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        if url not in routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return io.BytesIO(routes[url])
    return _open


class ProjectCopy(unittest.TestCase):
    """Copy the project to a temp folder and import its scripts from there."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = self.tmp / "proj"
        shutil.copytree(ROOT, self.proj, ignore=shutil.ignore_patterns("archive", "docs", "tests", "__pycache__", "*.zip",
                                                                       ".git", ".github"))
        # The real data/ and config/ change every day; tests use a frozen copy from 29.11.2026.
        for d in ("data", "config"):
            shutil.rmtree(self.proj / d, ignore_errors=True)
            shutil.copytree(FIX / "project" / d, self.proj / d)
        self.scripts = self.proj / ".agents/skills/eur-dashboard/scripts"
        sys.path.insert(0, str(self.scripts))
        for m in ("common", "fetch_nbp", "add_tavex", "build_dashboard", "verify_nbp_site", "collect_rates",
                  "check_alerts", "ways"):
            sys.modules.pop(m, None)

    def tearDown(self):
        sys.path.remove(str(self.scripts))
        shutil.rmtree(self.tmp)

    def run_main(self, module, *argv, routes=None):
        mod = importlib.import_module(module)
        out = io.StringIO()
        code = 0
        with mock.patch.object(sys, "argv", [module, *argv]), contextlib.redirect_stdout(out), \
                mock.patch("urllib.request.urlopen", fake_urlopen(routes or {})):
            try:
                mod.main()
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
                if not isinstance(e.code, int) and e.code:
                    out.write(str(e.code))
        return code, out.getvalue()


class EurDashboardTests(ProjectCopy):
    def api_routes(self):
        d = self.proj / "data"
        return {"https://api.nbp.pl/api/exchangerates/rates/a/eur/last/20/?format=json": (d / "nbp_a_last20.json").read_bytes(),
                "https://api.nbp.pl/api/exchangerates/rates/c/eur/last/20/?format=json": (d / "nbp_c_last20.json").read_bytes()}

    def xml_routes(self):
        base = "https://static.nbp.pl/dane/kursy/xml/"
        return {base + p.name: p.read_bytes() for p in FIX.glob("*.xml")}

    def test_fetch_nbp_joins_tables(self):
        before = (self.proj / "data/eur_14days.csv").read_text()
        code, out = self.run_main("fetch_nbp", routes=self.api_routes())
        self.assertEqual(code, 0, out)
        self.assertEqual((self.proj / "data/eur_14days.csv").read_text(), before)
        self.assertIn("Saved 14 common dates", out)

    def test_fetch_nbp_offline_changes_nothing(self):
        before = (self.proj / "data/nbp_a_last20.json").read_bytes()
        def down(req, timeout=None):
            raise urllib.error.URLError("no network")
        mod = importlib.import_module("fetch_nbp")
        with mock.patch.object(sys, "argv", ["fetch_nbp"]), mock.patch("urllib.request.urlopen", down), \
                self.assertRaises(SystemExit) as e:
            mod.main()
        self.assertIn("--from-cache", str(e.exception.code))
        self.assertEqual((self.proj / "data/nbp_a_last20.json").read_bytes(), before)

    @on_computer(SCRIPTS / "add_tavex.py")
    def test_add_tavex_checks(self):
        args = ["--date", "2026-11-30", "--time", "10:05", "--branch", "Warszawa Centrum", "--tier", "retail"]
        self.assertNotEqual(self.run_main("add_tavex", *args, "--skup", "4.56", "--sprzedaz", "4.37")[0], 0)  # swapped
        self.assertNotEqual(self.run_main("add_tavex", *args, "--skup", "4.00", "--sprzedaz", "4.60")[0], 0)  # >10% gap
        code, out = self.run_main("add_tavex", *args, "--skup", "4.37", "--sprzedaz", "4.56")
        self.assertEqual(code, 0, out)
        self.assertNotEqual(self.run_main("add_tavex", *args, "--skup", "4.37", "--sprzedaz", "4.56")[0], 0)  # duplicate
        rows = (self.proj / "data/tavex_log.csv").read_text().strip().splitlines()
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[-1].startswith("2026-11-30,10:05,Warszawa Centrum,retail,4.3700,4.5600"))

    @on_computer(SCRIPTS / "add_tavex.py")
    def test_add_tavex_import_from_page(self):
        page_csv = self.tmp / "tavex_log_download.csv"
        page_csv.write_text(  # same columns as the page's "Download notes (CSV)"
            "date,time,branch,tier,skup,sprzedaz,source\n"
            '2026-11-29,13:11,"Warszawa Centrum, ul. Świętokrzyska 32",retail,4.4040,4.5210,x\n'
            "2026-12-01,12:30,Warszawa Centrum,retail,4.3700,4.5600,noted at the branch\n", encoding="utf-8")
        code, out = self.run_main("add_tavex", "--import", str(page_csv))
        self.assertEqual(code, 0, out)
        self.assertIn("Skipped 1 record(s)", out)
        self.assertIn("2 record(s)", out)

    def test_build_dashboard(self):
        code, out = self.run_main("build_dashboard")
        self.assertEqual(code, 0, out)
        html = (self.proj / "eur_dashboard.html").read_text(encoding="utf-8")
        for ph in ("__FONTS__", "__NBP__", "__TAVEX__", "__OTHER__", "__HOLIDAYS__", "__BUILT__"):
            self.assertNotIn(ph, html)
        self.assertIn('"ask": 4.5234', html)
        self.assertIn("2026-11-27 (231/A/NBP/2026, 231/C/NBP/2026)", out)
        self.assertIn("Sprzedaż/ask − 1 = -0.05%", out)

    def test_holidays(self):
        common = importlib.import_module("common")
        h = common.polish_holidays([2026])
        self.assertEqual(h["2026-04-06"], "Easter Monday")
        self.assertEqual(h["2026-06-04"], "Corpus Christi")
        self.assertEqual(h["2026-11-11"], "Independence Day")
        self.assertIn("2026-12-24", h)

    @on_computer(SCRIPTS / "verify_nbp_site.py")
    def test_verify_nbp_site_ok(self):
        code, out = self.run_main("verify_nbp_site", routes=self.xml_routes())
        self.assertEqual(code, 0, out)
        res = json.loads((self.proj / "data/nbp_site_check.json").read_text())
        self.assertTrue(res["all_ok"])
        self.assertEqual([r["date"] for r in res["results"]], ["2026-11-27", "2026-11-20"])

    @on_computer(SCRIPTS / "verify_nbp_site.py")
    def test_verify_nbp_site_mismatch(self):
        routes = self.xml_routes()
        key = "https://static.nbp.pl/dane/kursy/xml/c231z261127.xml"
        routes[key] = routes[key].replace(b"4,5234", b"4,5299")
        code, out = self.run_main("verify_nbp_site", routes=routes)
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH 2026-11-27", out)


class DailyRunTests(ProjectCopy):
    """collect_rates.py, check_alerts.py, ways.py and the page data, with saved answers from 29 Nov 2026."""

    def routes(self):
        f = lambda n: (FIX / n).read_bytes()
        return {"https://tavex.pl/kantor-warszawa-centrum/?officeId=30": f("tavex_office30.html"),
                "https://klient.internetowykantor.pl/api/public/marketBrief": f("internetowykantor_marketbrief.json"),
                ("https://www.revolut.com/api/exchange/quote?amount=10000&country=LT&fromCurrency=EUR"
                 "&isRecipientNotRegistered=false&isRecipientAmount=false&toCurrency=PLN"): f("revolut_quote.json"),
                ("https://www.mastercard.com/marketingservices/public/mccom-services/currency-conversions/"
                 "conversion-rates?exchange_date=0000-00-00&transaction_currency=PLN"
                 "&cardholder_billing_currency=EUR&bank_fee=0&transaction_amount=100"): f("mastercard_rate.json"),
                "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml": f("ecb_hist_90d.xml")}

    def latest(self):
        return json.loads((self.proj / "data/rates_latest.json").read_text(encoding="utf-8"))

    def test_collect_all_sources(self):
        before = len((self.proj / "data/rates_history.csv").read_text().splitlines())
        code, out = self.run_main("collect_rates", routes=self.routes())
        self.assertEqual(code, 0, out)
        S = self.latest()["sources"]
        self.assertEqual((S["tavex"]["buy"], S["tavex"]["sell"]), (4.404, 4.521))
        self.assertEqual(S["tavex"]["details"]["big"], {"buy": 4.41, "sell": 4.514, "from_eur": 907.03})
        self.assertEqual((S["internetowykantor"]["buy"], S["internetowykantor"]["sell"]), (4.4513, 4.4813))
        self.assertAlmostEqual(S["revolut"]["mid"], 4.4486945, places=6)
        self.assertEqual(S["revolut"]["details"]["weekend_fee_pct_now"], 1.0)
        self.assertAlmostEqual(S["mastercard"]["mid"], 4.463299, places=6)
        self.assertEqual((S["ecb"]["mid"], S["ecb"]["rate_date"]), (4.4678, "2026-11-27"))
        self.assertTrue(S["nbp"]["ok"])
        after = len((self.proj / "data/rates_history.csv").read_text().splitlines())
        self.assertEqual(after - before, 5)

    def test_collect_keeps_going_when_a_source_fails(self):
        routes = self.routes()
        del routes["https://tavex.pl/kantor-warszawa-centrum/?officeId=30"]          # 404
        routes["https://klient.internetowykantor.pl/api/public/marketBrief"] = b"<html>blocked</html>"
        code, out = self.run_main("collect_rates", routes=routes)
        self.assertEqual(code, 0, out)
        S = self.latest()["sources"]
        self.assertFalse(S["tavex"]["ok"])
        self.assertIn("HTTP 404", S["tavex"]["error"])
        self.assertEqual(S["tavex"]["buy"], 4.404)          # last good value kept for the page
        self.assertFalse(S["internetowykantor"]["ok"])
        self.assertTrue(S["revolut"]["ok"] and S["ecb"]["ok"])
        self.assertIn("failed: tavex, internetowykantor", out)

    def test_tavex_layout_change_is_reported(self):
        mod = importlib.import_module("collect_rates")
        with self.assertRaises(mod.SourceError):
            mod.parse_tavex(b"<html>new layout</html>", "30")

    def test_ways_numbers(self):
        ways = importlib.import_module("ways")
        fees = json.loads((self.proj / "config/fees.json").read_text(encoding="utf-8"))
        W = {w["id"]: w for w in ways.ways(500, self.latest(), fees, weekend=True)}
        self.assertAlmostEqual(W["rv-card"]["eur"], 500 / 4.4486945065852414 * 1.01, places=6)
        self.assertAlmostEqual(W["sw-card"]["eur"], 500 * 0.2240495 * 1.0245, places=6)
        self.assertAlmostEqual(W["sw-atm"]["eur"], 500 * 0.2240495 * 1.0245 + 3.0, places=6)   # 2% < €3 minimum
        self.assertAlmostEqual(W["tavex"]["eur"], 500 / 4.404 * 1.005, places=6)   # 0.5% for euro cash at home
        self.assertEqual([w["id"] for w in ways.ways(500, self.latest(), fees, weekend=True)][:3], ["ecb", "ik", "rv-card"])
        over = {w["id"]: w for w in ways.ways(500, self.latest(), fees, weekend=False, used={"rv_exchanged": 1000})}
        self.assertAlmostEqual(over["rv-card"]["eur"], 500 / 4.4486945065852414 * 1.01, places=6)  # fair usage 1%
        big = {w["id"]: w for w in ways.ways(5000, self.latest(), fees)}
        self.assertAlmostEqual(big["tavex"]["eur"], 5000 / 4.41 + 5000 / 4.41 * 0.005, places=6)  # better tier

    def test_revolut_weekend_window(self):
        ways = importlib.import_module("ways")
        import datetime as dt
        utc = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc)
        self.assertFalse(ways.revolut_weekend(utc(2026, 11, 27, 21, 59)))   # Fri 16:59 New York (EST)
        self.assertTrue(ways.revolut_weekend(utc(2026, 11, 27, 22, 0)))     # Fri 17:00
        self.assertTrue(ways.revolut_weekend(utc(2026, 11, 29, 22, 59)))    # Sun 17:59
        self.assertFalse(ways.revolut_weekend(utc(2026, 11, 29, 23, 0)))    # Sun 18:00
        self.assertTrue(ways.revolut_weekend(utc(2026, 7, 10, 21, 0)))      # Fri 17:00 EDT in summer

    def test_alerts_once_a_day(self):
        cfg = {"rules": [{"id": "t", "label": "Tavex buys at 4.40 or more", "source": "tavex", "field": "buy",
                          "op": ">=", "value": 4.40},
                         {"id": "e", "label": "ECB at 4.40 or lower", "source": "ecb", "field": "mid",
                          "op": "<=", "value": 4.40}]}
        (self.proj / "config/alerts.json").write_text(json.dumps(cfg))
        (self.proj / "data/alerts_state.json").unlink(missing_ok=True)
        shown = []
        mod = importlib.import_module("check_alerts")
        with mock.patch.object(mod, "notify", lambda t, b: shown.append(b) or True):
            code, out = self.run_main("check_alerts")
            self.assertEqual(code, 0, out)
            code, out = self.run_main("check_alerts")
        self.assertEqual(len(shown), 1)
        self.assertIn("Tavex buys at 4.40 or more", shown[0])
        st = json.loads((self.proj / "data/alerts_status.json").read_text())
        self.assertEqual([r["met"] for r in st["rules"]], [True, False])

    def test_alerts_saved_from_the_page_are_imported(self):
        import os, time
        dl = self.tmp / "Downloads"; dl.mkdir()
        page = {"_help": "x", "rules": [{"id": "tavex-buy-above-44200", "label": "Tavex buys euros at 4.4200 or more",
                                         "source": "tavex", "field": "buy", "op": ">=", "value": 4.42},
                                        {"source": "ecb", "field": "mid", "op": "<=", "value": "4.39"}]}
        time.sleep(0.01)
        (dl / "eur_alerts (1).json").write_text(json.dumps(page), encoding="utf-8")
        shown = []
        mod = importlib.import_module("check_alerts")
        with mock.patch.dict(os.environ, {"EUR_DOWNLOADS": str(dl)}), \
                mock.patch.object(mod, "notify", lambda t, b: shown.append(b) or True):
            code, out = self.run_main("check_alerts")
            self.assertEqual(code, 0, out)
            self.assertIn("Took 2 alert rule(s)", out)
            cfg = json.loads((self.proj / "config/alerts.json").read_text(encoding="utf-8"))
            self.assertEqual([r["value"] for r in cfg["rules"]], [4.42, 4.39])
            self.assertEqual(cfg["rules"][1]["id"], "ecb-mid-2")
            code, out = self.run_main("check_alerts")            # same file again: nothing new
            self.assertNotIn("Took", out)
            time.sleep(0.01)
            (dl / "eur_alerts (2).json").write_text('{"rules": [{"source": "tavex", "field": "buy", "value": 44.2}]}')
            code, out = self.run_main("check_alerts")
            self.assertIn("Skipped eur_alerts (2).json", out)
        cfg = json.loads((self.proj / "config/alerts.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cfg["rules"]), 2)                    # bad file did not replace good rules
        self.assertEqual(shown, [])                               # 4.404 < 4.42 and 4.4678 > 4.39: none met

    def test_build_with_collected_rates(self):
        code, out = self.run_main("build_dashboard")
        self.assertEqual(code, 0, out)
        html = (self.proj / "eur_dashboard.html").read_text(encoding="utf-8")
        for ph in ("__LIVE__", "__FEES__", "__ALERTS__", "__ECB__", "__META__"):
            self.assertNotIn(ph, html)
        self.assertIn('"eur_per_pln": 0.2240495', html)
        self.assertIn("Revolut card, pay in złoty", out)
        self.assertIn("tavex.pl website, collected automatically", html)


@on_computer(ROOT / ".agents/skills/nbp-rate")
class NbpRateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        sys.path.insert(0, str(ROOT / ".agents/skills/nbp-rate/scripts"))
        sys.modules.pop("nbp_rate", None)
        self.m = importlib.import_module("nbp_rate")
        rate = json.dumps({"table": "A", "currency": "dolar amerykański", "code": "USD",
                           "rates": [{"no": "172/A/NBP/2026", "effectiveDate": "2026-09-04", "mid": 3.7145}]}).encode()
        api = "https://api.nbp.pl/api/exchangerates/rates/a/usd/"
        self.routes = {api + "2026-09-04/?format=json": rate,
                       api + "2026-08-23/2026-09-06/?format=json": rate}  # Sunday 6 Sep → last earlier rate

    def tearDown(self):
        sys.path.pop(0)
        shutil.rmtree(self.tmp)

    def call(self, *argv):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["nbp_rate", *argv]), contextlib.redirect_stdout(out), \
                mock.patch("urllib.request.urlopen", fake_urlopen(self.routes)):
            self.m.main()
        return out.getvalue()

    def test_lesson_check_rate_and_amount(self):
        out = self.call("--currency", "USD", "--date", "2026-09-04", "--amount-pln", "371.45",
                        "--out", str(self.tmp / "rate.json"))
        self.assertIn("1 USD = 3.7145 PLN (NBP 172/A/NBP/2026", out)
        self.assertIn("= 100.00 USD", out)
        self.assertEqual(json.loads((self.tmp / "rate.json").read_text())["amount"], 100.0)

    def test_weekend_uses_previous_rate(self):
        out = self.call("--currency", "USD", "--date", "2026-09-06", "--out", str(self.tmp / "rate.json"))
        self.assertIn("used the last earlier rate from 2026-09-04", out)

    def test_csv(self):
        src = self.tmp / "purchases.csv"
        src.write_text("item,purchase_date,amount_pln\nA,2026-09-04,371.45\nB,2026-09-06,100\n", encoding="utf-8-sig")
        before = src.read_bytes()
        out = self.call("--currency", "USD", "--csv", str(src))
        self.assertEqual(src.read_bytes(), before)
        rows = (self.tmp / "purchases_usd.csv").read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(rows[1].startswith("A,2026-09-04,371.45,100.00,3.7145,2026-09-04"))
        self.assertTrue(rows[2].startswith("B,2026-09-06,100,26.92,3.7145,2026-09-04"))
        self.assertIn("Total: 471.45 PLN = 126.92 USD", out)


if __name__ == "__main__":
    unittest.main()
