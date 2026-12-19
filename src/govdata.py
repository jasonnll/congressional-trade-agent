"""
src/govdata.py
"DC convergence" data (2026-12-19, owner's request, modeled on Quiver's DC Insider idea): does the company behind a
Congress or insider buy also lobby the federal government and win federal contracts?

Sources (both free, no key needed; an optional LDA_API_KEY raises the Senate rate limit):
  - Senate Lobbying Disclosure Act database: GET https://lda.senate.gov/api/v1/filings/?client_name=...&filing_year=...
    Self-filers report `expenses`, outside lobbying firms report `income` for the client; quarterly.
  - USAspending.gov: POST https://api.usaspending.gov/api/v2/search/spending_by_award/ (contract awards, last 12 months).

Both APIs key on company NAMES, not tickers, so a company is matched only when the normalized name is IDENTICAL
(no fuzzy matching): low recall, high precision. A miss means "no data", never "no lobbying".

Advisory only: the result goes to the AI as context and into signal_context. It never blocks, forces or sizes a
trade, and every failure is fail-open (recorded in `failures`, the signal is scored without it). Results are cached
in `meta` for GOVDATA_CACHE_DAYS.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from src import config, database as db

logger = logging.getLogger("GOVDATA")

LDA_URL = "https://lda.senate.gov/api/v1/filings/"
USASPENDING_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
QUARTERS = {"first_quarter": 1, "second_quarter": 2, "third_quarter": 3, "fourth_quarter": 4}

_http: Any = requests  # patched in tests
failures: List[str] = []  # reset by main each run; shown in the journal


def _sleep(seconds: float) -> None:  # patched in tests
    time.sleep(seconds)


_SUFFIXES = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "LLC", "LP", "PLC", "NV", "SA",
    "AG", "THE", "HOLDINGS", "HOLDING", "GROUP", "COMMON", "STOCK", "ORDINARY", "SHARES", "SHARE", "CLASS", "A", "B",
    "C", "ADS", "ADR", "NEW", "DE", "DEL", "USA", "US", "AMERICA", "COM",
}


def normalize_name(name: Optional[str]) -> str:
    """Upper-case company name without punctuation and corporate-form words ('Lockheed Martin Corp.' ->
    'LOCKHEED MARTIN'). Empty string when nothing distinctive is left."""
    if not name:
        return ""
    text = re.sub(r"\([^)]*\)", " ", str(name).upper())  # drop "(LMT)" style tails
    text = re.sub(r"[^A-Z0-9 ]+", " ", text.replace("&", " AND "))
    words = [w for w in text.split() if w not in _SUFFIXES]
    return " ".join(words)


# --- cache ---------------------------------------------------------------------------------

def _cache_get(key: str, today: date) -> Optional[Dict[str, Any]]:
    raw = db.get_meta(key)
    if not raw:
        return None
    try:
        entry = json.loads(raw)
        fetched = date.fromisoformat(entry["fetched"])
    except (ValueError, KeyError, TypeError):
        return None
    if (today - fetched).days > config.GOVDATA_CACHE_DAYS:
        return None
    return entry


def _cache_put(key: str, today: date, data: Any) -> None:
    db.set_meta(key, json.dumps({"fetched": today.isoformat(), "data": data}))


# --- lobbying (Senate LDA) -----------------------------------------------------------------

def _amount(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def parse_lobbying(results: List[Dict[str, Any]], norm: str) -> Dict[str, float]:
    """{'2026Q3': dollars} for filings whose client name matches `norm` exactly. A filing's amount is `expenses`
    (a company lobbying for itself) or else `income` (what a lobbying firm was paid by the client)."""
    out: Dict[str, float] = {}
    for r in results or []:
        client = (r.get("client") or {}).get("name")
        if normalize_name(client) != norm:
            continue
        q = QUARTERS.get(str(r.get("filing_period") or ""))
        year = r.get("filing_year")
        if not q or not year:
            continue
        amount = _amount(r.get("expenses")) or _amount(r.get("income"))
        key = f"{int(year)}Q{q}"
        out[key] = out.get(key, 0.0) + amount
    return out


def fetch_lobbying(name: str, years: List[int]) -> Dict[str, float]:
    """Quarterly lobbying dollars for a company (exact normalized-name match). Raises requests/ValueError on failure."""
    norm = normalize_name(name)
    if not norm:
        return {}
    headers = {"User-Agent": config.HTTP_USER_AGENT}
    if config.LDA_API_KEY:
        headers["Authorization"] = f"Token {config.LDA_API_KEY}"
    total: Dict[str, float] = {}
    for year in years:
        url: Optional[str] = LDA_URL
        params: Optional[Dict[str, Any]] = {"filing_year": year, "client_name": norm.title(), "page_size": 25}
        for _page in range(config.GOVDATA_MAX_PAGES):
            resp = _http.get(url, params=params, headers=headers, timeout=30)
            if resp.status_code == 429:
                _sleep(5)
                raise requests.RequestException("Senate LDA rate limit (HTTP 429)")
            resp.raise_for_status()
            body = resp.json()
            for k, v in parse_lobbying(body.get("results") or [], norm).items():
                total[k] = total.get(k, 0.0) + v
            url, params = body.get("next"), None  # `next` is a full URL
            if not url:
                break
            _sleep(config.GOVDATA_PAUSE_SECONDS)
        _sleep(config.GOVDATA_PAUSE_SECONDS)
    return total


def lobbying(name: str, today: date) -> Optional[Dict[str, float]]:
    norm = normalize_name(name)
    if not norm:
        return None
    key = f"govdata_lobbying:{norm}"
    hit = _cache_get(key, today)
    if hit is not None:
        return hit["data"]
    try:
        data = fetch_lobbying(name, [today.year - 1, today.year])
    except (requests.RequestException, ValueError) as e:
        failures.append(f"lobbying {norm}: {str(e)[:120]}")
        return None
    _cache_put(key, today, data)
    return data


# --- federal contracts (USAspending) -------------------------------------------------------

def parse_contracts(results: List[Dict[str, Any]], norm: str) -> Tuple[float, int]:
    """(total dollars, award count) of awards whose recipient name matches `norm` exactly."""
    total, count = 0.0, 0
    for r in results or []:
        if normalize_name(r.get("Recipient Name")) != norm:
            continue
        total += _amount(r.get("Award Amount"))
        count += 1
    return total, count


def fetch_contracts(name: str, today: date) -> Dict[str, Any]:
    norm = normalize_name(name)
    body = {
        "filters": {
            "recipient_search_text": [norm],
            "award_type_codes": ["A", "B", "C", "D"],  # contracts, not grants
            "time_period": [{"start_date": (today - timedelta(days=365)).isoformat(), "end_date": today.isoformat()}],
        },
        "fields": ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency"],
        "limit": 100, "page": 1, "sort": "Award Amount", "order": "desc",
    }
    resp = _http.post(USASPENDING_URL, json=body, headers={"User-Agent": config.HTTP_USER_AGENT}, timeout=45)
    resp.raise_for_status()
    total, count = parse_contracts(resp.json().get("results") or [], norm)
    return {"usd_12m": total, "awards": count}


def contracts(name: str, today: date) -> Optional[Dict[str, Any]]:
    norm = normalize_name(name)
    if not norm:
        return None
    key = f"govdata_contracts:{norm}"
    hit = _cache_get(key, today)
    if hit is not None:
        return hit["data"]
    try:
        data = fetch_contracts(name, today)
    except (requests.RequestException, ValueError) as e:
        failures.append(f"contracts {norm}: {str(e)[:120]}")
        return None
    _cache_put(key, today, data)
    return data


# --- quarters and convergence --------------------------------------------------------------

def last_complete_quarters(today: date, n: int = 2) -> List[str]:
    """The `n` newest quarters (newest first, e.g. ['2026Q3', '2026Q2']) that ended at least
    GOVDATA_QUARTER_SETTLE_DAYS ago, so late filers (due 20 days after quarter end) are in."""
    out: List[str] = []
    year, q = today.year, (today.month - 1) // 3 + 1
    while len(out) < n:
        q -= 1
        if q == 0:
            year, q = year - 1, 4
        end_month = q * 3
        end = date(year + (end_month // 12), end_month % 12 + 1, 1) - timedelta(days=1)
        if (today - end).days >= config.GOVDATA_QUARTER_SETTLE_DAYS:
            out.append(f"{year}Q{q}")
    return out


def lobbying_growth(spend: Dict[str, float], today: date) -> Optional[Dict[str, Any]]:
    """{'latest': q, 'prior': q, 'latest_usd', 'prior_usd', 'growth_pct'}; None without two usable quarters.
    A prior quarter under GOVDATA_MIN_LOBBYING_USD gives no percentage (a tiny base would make any growth huge)."""
    latest, prior = last_complete_quarters(today, 2)
    a, b = spend.get(latest, 0.0), spend.get(prior, 0.0)
    if a <= 0 and b <= 0:
        return None
    pct = round((a - b) / b * 100, 1) if b >= config.GOVDATA_MIN_LOBBYING_USD else None
    return {"latest": latest, "prior": prior, "latest_usd": round(a), "prior_usd": round(b), "growth_pct": pct}


def convergence(filing: Dict[str, Any], today: date) -> Optional[Dict[str, Any]]:
    """DC-convergence summary for one filing's company, or None when nothing could be read or matched.

    `legs` counts the independent signals present: the disclosed buy itself, real lobbying spend, real federal
    contract awards. Only the company-level legs (lobbying, contracts) are looked up here.
    """
    if not config.CONVERGENCE_ENABLED:
        return None
    name = filing.get("asset_description") or ""
    if not normalize_name(name):
        return None
    spend = lobbying(name, today)
    awards = contracts(name, today)
    if spend is None and awards is None:
        return None
    growth = lobbying_growth(spend, today) if spend else None
    lobbies = bool(growth and (growth["latest_usd"] >= config.GOVDATA_MIN_LOBBYING_USD
                               or growth["prior_usd"] >= config.GOVDATA_MIN_LOBBYING_USD))
    contracted = bool(awards and awards["usd_12m"] >= config.GOVDATA_MIN_CONTRACT_USD)
    legs = ["buy"] + (["lobbying"] if lobbies else []) + (["contracts"] if contracted else [])
    return {"legs": legs, "lobbying": growth, "contracts": awards if contracted else None,
            "checked": today.isoformat()}


def describe(dc: Dict[str, Any]) -> str:
    """One line for the AI payload."""
    parts = []
    g = dc.get("lobbying")
    if "lobbying" in dc.get("legs", []) and g:
        pct = f", {g['growth_pct']:+.0f}% vs {g['prior']}" if g.get("growth_pct") is not None else ""
        parts.append(f"federal lobbying ${g['latest_usd']:,} in {g['latest']}{pct}")
    c = dc.get("contracts")
    if c:
        parts.append(f"${c['usd_12m']:,.0f} in federal contracts over the last 12 months ({c['awards']} awards listed)")
    n = len(dc.get("legs", []))
    return f"{n} of 3 legs" + (": " + "; ".join(parts) if parts else ": no lobbying or contract data found for this company name")
