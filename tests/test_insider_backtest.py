"""Insider backtest: parses SEC Form 4 data sets and replays purchases through the bot's insider rules."""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta

from src import insider_backtest as ib


def _tsv(header, rows):
    return "\t".join(header) + "\n" + "\n".join("\t".join(r) for r in rows) + "\n"


def dataset(filings):
    """filings: (acc, ticker, filed DD-MON-YYYY, relationship, title, plan, [(code, shares, price, owned_after)])"""
    subs = _tsv(["ACCESSION_NUMBER", "FILING_DATE", "DOCUMENT_TYPE", "ISSUERTRADINGSYMBOL", "AFF10B5ONE"],
                [[a, f, "4", t, "1" if plan else "0"] for a, t, f, rel, title, plan, _ in filings])
    owners = _tsv(["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNER_RELATIONSHIP", "RPTOWNER_TITLE"],
                  [[a, "cik-" + a, rel, title] for a, t, f, rel, title, plan, _ in filings])
    trans = _tsv(["ACCESSION_NUMBER", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES", "TRANS_PRICEPERSHARE",
                  "TRANS_ACQUIRED_DISP_CD", "SHRS_OWND_FOLWNG_TRANS"],
                 [[a, f, code, str(sh), str(px), "A", str(after)]
                  for a, t, f, rel, title, plan, rows in filings for code, sh, px, after in rows])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", subs)
        z.writestr("REPORTINGOWNER.tsv", owners)
        z.writestr("NONDERIV_TRANS.tsv", trans)
    return buf.getvalue()


class Bars:
    """Every stock rises 0.1% a day from $10; SPY, RSP and IWM are flat. ZZZ has no prices."""
    def daily_bars(self, symbols, start):
        days = [(start + timedelta(days=i)).isoformat() for i in range(600)]
        out = {}
        for s in symbols:
            if s == "ZZZ":
                continue
            flat = s in ("SPY", "RSP", "IWM")
            out[s] = [(d, 100.0 if flat else 10.0 * 1.001 ** i, 1000.0) for i, d in enumerate(days)]
        return out


FILINGS = [
    ("a1", "ACME", "15-JAN-2025", "Officer", "Chief Executive Officer", False, [("P", 20000, 10.0, 220000)]),
    ("a2", "ACME", "20-JAN-2025", "Director", "", False, [("P", 15000, 10.0, 15000)]),  # cluster, raised a lot
    ("a3", "BETA", "10-FEB-2025", "Officer", "VP Sales", True, [("P", 50000, 10.0, 60000)]),  # 10b5-1 plan
    ("a4", "GAMA", "12-FEB-2025", "TenPercentOwner", "", False, [("P", 50000, 10.0, 60000)]),  # not officer/director
    ("a5", "DELT", "01-MAR-2025", "Director", "", False, [("S", 50000, 10.0, 0)]),  # a sale
    ("a6", "EPSI", "05-MAR-2025", "Officer", "CFO", False, [("P", 5000, 10.0, 1000000)]),  # $50k: under $100k
    ("a7", "ZZZ", "06-MAR-2025", "Director", "", False, [("P", 20000, 10.0, 20000)]),  # no prices
]


def test_parse_keeps_purchases_with_roles_and_flags():
    rows = {r["accession"]: r for r in ib.parse_dataset(dataset(FILINGS))}
    assert set(rows) == {"a1", "a2", "a3", "a4", "a6", "a7"}  # the sale is dropped
    a1 = rows["a1"]
    assert (a1["ticker"], a1["filed"], a1["value"], a1["officer"], a1["c_suite"]) == \
        ("ACME", "2025-01-15", 200000.0, True, True)
    assert round(a1["holding_increase"], 2) == 0.1
    assert rows["a3"]["plan"] and not rows["a4"]["officer"] and not rows["a4"]["director"]
    assert rows["a6"]["c_suite"]


def test_report_applies_bot_rules_and_one_position_per_stock(tmp_path, monkeypatch):
    monkeypatch.setattr(ib, "REPORT_DIR", tmp_path)
    data = dataset(FILINGS)
    report = ib.run(today=date(2025, 3, 31), quarters=1, source=Bars(), fetch=lambda y, q: data)
    assert report["eligible_bot_rules"] == 3          # a1, a2, a7 (a3 plan, a4 role, a6 under $100k)
    assert report["bot_rule_signals_unpriced"] == 1   # ZZZ
    base = report["scenarios"]["Bot's insider rules (officer/director, no 10b5-1, $100k+)"]
    assert base["trades"] == 1                        # ACME once: a2 arrives while a1 is held
    assert base["avg_excess_pct"] > 0
    wide = report["scenarios"]["Wider net: officer/director buys $10k+"]
    assert wide["trades"] == 2                        # adds EPSI
    assert report["scenarios"]["CEO or CFO bought"]["trades"] == 1
    assert "Cluster" in (tmp_path / "insider_backtest.md").read_text()
    assert base["avg_excess_ew_pct"] == base["avg_excess_pct"]  # flat RSP/IWM like SPY in the fake prices
    assert "Vs equal-weight (RSP)" in (tmp_path / "insider_backtest.md").read_text()


def test_quarters_back():
    assert ib.quarters_back(date(2026, 12, 5), 3) == [(2026, 4), (2026, 3), (2026, 2)]
    assert ib.quarters_back(date(2026, 2, 1), 2) == [(2026, 1), (2025, 4)]


def test_unreadable_quarter_is_noted_not_fatal():
    def fetch(y, q):
        if q == 4:
            return None
        raise ValueError("bad zip")
    rows, notes = ib.load_purchases(date(2026, 12, 5), 2, fetch)
    assert rows == [] and "not published" in notes[0] and "unreadable" in notes[1]
