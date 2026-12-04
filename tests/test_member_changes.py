"""New and outgoing members: chamber start dates, the dashboard payload and the journal line (reporting only)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from src import database as db, house_clerk, member_changes
from src.summary import build_summary
from tests.conftest import make_filing

TODAY = date(2027, 1, 20)


def _member(slug, name, chamber="House", since="2019-01-03", **kw):
    return {"slug": slug, "last": slug.split("-")[-1], "name": name, "party": kw.get("party", "D"),
            "state": kw.get("state", "CA"), "district": kw.get("district", 11 if chamber == "House" else None),
            "chamber": chamber, **({"since": since} if since else {})}


def _setup():
    db.init_db()
    current = {
        "house:CA11": _member("alex-newman", "Alex Newman", since="2027-01-03", party="R", district=11),
        "senate:OH:moved": _member("sam-moved", "Sam Moved", chamber="Senate", since="2027-01-03", state="OH"),
        "house:TX02": _member("long-timer", "Long Timer", since="2013-01-03", state="TX", district=2),
        "house:NY04": _member("no-date", "No Date", since=None, state="NY", district=4),
    }
    db.set_meta("legislators_v2", json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(),
                                              "members": current}))
    history = {m["slug"]: {**m, "last_seen": TODAY.isoformat()} for m in current.values()}
    history["gone-member"] = {**_member("gone-member", "Gone Member", state="FL", district=7), "last_seen": "2027-01-02"}
    db.set_meta("member_history", json.dumps(history))


def test_chamber_since_counts_only_the_current_chamber():
    terms = [{"type": "rep", "start": "2015-01-03"}, {"type": "rep", "start": "2017-01-03"},
             {"type": "sen", "start": "2027-01-03"}]
    assert house_clerk.chamber_since(terms) == "2027-01-03"
    assert house_clerk.chamber_since(terms[:2]) == "2015-01-03"
    assert house_clerk.chamber_since([]) is None


def test_new_and_outgoing_members_with_their_trades_and_positions():
    _setup()
    db.record_filing(make_filing(trade_uid="n1", member_slug="alex-newman", ticker="AAPL",
                                 transaction_date="2027-01-08", disclosure_date="2027-01-15"), "STALE")
    db.record_filing(make_filing(trade_uid="old", member_slug="gone-member", ticker="MSFT",
                                 transaction_date="2026-10-01", disclosure_date="2026-10-20"), "EXECUTED")
    db.record_filing(make_filing(trade_uid="late", member_slug="gone-member", ticker="MSFT", action="SELL",
                                 transaction_date="2026-12-20", disclosure_date="2027-01-10"), "SELL_SIGNAL")
    db.record_position_opened("old", "gone-member", "MSFT", "o1", 100.0, 0.25)

    mc = member_changes.member_changes(TODAY)
    assert [r["slug"] for r in mc["new"]] == ["sam-moved", "alex-newman"]  # long-timer and no-date are not new
    newman = next(r for r in mc["new"] if r["slug"] == "alex-newman")
    assert (newman["buys"], newman["sells"], newman["seat"]) == (1, 0, "CA-11")
    assert next(r for r in mc["new"] if r["slug"] == "sam-moved")["seat"] == "OH"

    [gone] = mc["outgoing"]
    assert gone["slug"] == "gone-member" and gone["last_seen"] == "2027-01-02"
    assert (gone["buys"], gone["sells"]) == (0, 1)  # only what was disclosed after they left the list
    assert [p["ticker"] for p in gone["open_positions"]] == ["MSFT"]

    line = member_changes.journal_line(mc)
    assert line.startswith("- **Member changes**: 2 new: ") and "Alex Newman (R-CA-11, since 2027-01-03; 1 buys / 0 sells" in line
    assert "1 outgoing" in line and "open positions mirrored from outgoing members: MSFT (Gone Member)" in line


def test_quiet_when_nothing_changed_or_no_member_list():
    db.init_db()
    mc = member_changes.member_changes(TODAY)
    assert mc["available"] is False and member_changes.journal_line(mc) is None
    db.set_meta("legislators_v2", json.dumps({"fetched_at": "2027-01-20T00:00:00+00:00",
                                              "members": {"house:TX02": _member("long-timer", "Long Timer")}}))
    assert member_changes.journal_line(member_changes.member_changes(TODAY)) is None


def test_dashboard_summary_includes_member_changes():
    _setup()
    s = build_summary([], {"view_only": True}, True)
    assert s["member_changes"]["available"] and "outgoing" in s["member_changes"]
