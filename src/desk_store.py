"""
src/desk_store.py
The trading desk's own ledger (config.DESK_DB_PATH) and its read-only views: what src/main.py, the dashboard and
the public static site need. Standard library only (the Netlify build installs nothing else); src/desk.py runs the
desk and writes here.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from src import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS desk_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at TEXT NOT NULL,
    stocks_open INTEGER,
    checked_json TEXT,         -- Scout: every symbol checked, highest volume first (top 40 kept)
    flagged_json TEXT,
    errors_json TEXT
);
CREATE TABLE IF NOT EXISTS desk_ideas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT UNIQUE NOT NULL,  -- symbol|flagged_at: also seeds the broker client_order_id
    symbol TEXT NOT NULL,
    asset TEXT NOT NULL,
    flagged_at TEXT NOT NULL,
    rel_volume REAL, change_pct REAL, price REAL,
    news_json TEXT, plan_json TEXT,
    verdict TEXT,              -- BUY | WAIT | SKIP | BLOCKED (no plan / AI down)
    argument TEXT, conviction INTEGER,
    action TEXT,               -- BOUGHT | NOT_BOUGHT | NONE
    action_note TEXT,
    rules_version TEXT
);
CREATE TABLE IF NOT EXISTS desk_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_uid TEXT UNIQUE NOT NULL,
    symbol TEXT NOT NULL,          -- order symbol (AAPL, SOL/USD)
    broker_symbol TEXT NOT NULL,   -- Alpaca position symbol (AAPL, SOLUSD)
    asset TEXT NOT NULL,
    entry_order_id TEXT NOT NULL,
    notional REAL NOT NULL,
    qty REAL DEFAULT 0,
    entry_price REAL,
    fill_final INTEGER DEFAULT 0,
    target REAL NOT NULL, stop REAL NOT NULL, reward_risk REAL,
    atr REAL,                      -- Charts' ATR at entry: sets the trailing stop
    high_water REAL,               -- highest price seen since entry
    trailing INTEGER DEFAULT 0,    -- 1 once the first target was hit: the stop trails, nothing is sold at targets
    next_review_at TEXT,           -- when the Skeptic re-argues HOLD or SELL
    review_json TEXT,              -- the latest review {at, verdict, argument}
    opened_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',   -- OPEN | CLOSED | CANCELLED
    last_price REAL, last_price_at TEXT,
    pending_exit_reason TEXT,
    exit_reason TEXT, exit_order_id TEXT, exit_price REAL, exit_fill_final INTEGER DEFAULT 0,
    closed_at TEXT,
    rules_version TEXT
);
CREATE TABLE IF NOT EXISTS desk_meta (key TEXT PRIMARY KEY, value TEXT);
"""


# ------------------------------------------------------------------ storage

@contextlib.contextmanager
def connect(read_only: bool = False) -> Iterator[sqlite3.Connection]:
    path = Path(config.DESK_DB_PATH)
    if read_only:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        if not read_only:
            conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as c:
        c.executescript(SCHEMA)


def rows(sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    """Read-only query; empty when the desk has never run (no file yet)."""
    if not Path(config.DESK_DB_PATH).exists():
        return []
    try:
        with connect(read_only=True) as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:  # file exists but tables don't yet
        return []


def execute(sql: str, params: tuple = ()) -> int:
    with connect() as c:
        return c.execute(sql, params).lastrowid


def get_meta(key: str) -> Optional[str]:
    r = rows("SELECT value FROM desk_meta WHERE key = ?", (key,))
    return r[0]["value"] if r else None


def set_meta(key: str, value: str) -> None:
    execute("INSERT INTO desk_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))


def open_positions() -> List[Dict[str, Any]]:
    return rows("SELECT * FROM desk_positions WHERE status = 'OPEN' ORDER BY opened_at")


def update_position(pid: int, **fields: Any) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    execute(f"UPDATE desk_positions SET {cols} WHERE id = ?", (*fields.values(), pid))


def broker_symbol(symbol: str) -> str:
    return symbol.replace("/", "")


# ------------------------------------------------------------------ read by src/main.py

def held_by_symbol() -> Dict[str, float]:
    """Settled desk shares/coins per Alpaca position symbol (for the main ledger-vs-broker check)."""
    out: Dict[str, float] = {}
    for p in rows("SELECT broker_symbol, qty FROM desk_positions WHERE status = 'OPEN' AND fill_final = 1"):
        out[p["broker_symbol"]] = out.get(p["broker_symbol"], 0.0) + float(p["qty"] or 0)
    return out


def unsettled_symbols() -> set:
    """Desk symbols with an order still filling: the ledger check skips them, as it does its own."""
    r = rows("SELECT broker_symbol FROM desk_positions WHERE (status = 'OPEN' AND COALESCE(fill_final, 0) = 0) "
             "OR (status = 'CLOSED' AND exit_order_id IS NOT NULL AND COALESCE(exit_fill_final, 0) = 0)")
    return {p["broker_symbol"] for p in r}


def holds(symbol: str) -> bool:
    """True when the desk has an open position in this symbol (filled or not)."""
    return bool(rows("SELECT 1 FROM desk_positions WHERE status = 'OPEN' AND broker_symbol = ? LIMIT 1",
                     (broker_symbol(symbol),)))


def exposure() -> float:
    return sum(p["notional"] for p in open_positions())


def pnl() -> Dict[str, float]:
    """Realized (closed, priced) and open (last price) dollars."""
    realized = open_ = 0.0
    for p in rows("SELECT * FROM desk_positions WHERE status != 'CANCELLED' AND entry_price IS NOT NULL"):
        if p["status"] == "CLOSED" and p["exit_price"]:
            realized += (p["exit_price"] - p["entry_price"]) * p["qty"]
        elif p["status"] == "OPEN" and p["last_price"]:
            open_ += (p["last_price"] - p["entry_price"]) * p["qty"]
    return {"realized": round(realized, 2), "open": round(open_, 2), "total": round(realized + open_, 2)}


def overview() -> Dict[str, Any]:
    """Everything the dashboard's desk card shows. Read-only; standard library only (the static site uses it)."""
    last_run = rows("SELECT * FROM desk_runs ORDER BY id DESC LIMIT 1")
    ideas = rows("SELECT * FROM desk_ideas ORDER BY id DESC LIMIT 40")
    for i in ideas:
        i["news"] = json.loads(i.pop("news_json") or "null")
        i["plan"] = json.loads(i.pop("plan_json") or "null")
    positions = rows("SELECT * FROM desk_positions WHERE status != 'CANCELLED' ORDER BY id DESC LIMIT 200")
    closed = [p for p in positions if p["status"] == "CLOSED" and p["exit_price"] and p["entry_price"]]
    for p in positions:
        p["review"] = json.loads(p.pop("review_json", None) or "null")
        ref = p["exit_price"] if p["status"] == "CLOSED" else p["last_price"]
        if p["entry_price"] and ref:
            p["pnl"] = round((ref - p["entry_price"]) * p["qty"], 2)
            p["return_pct"] = round((ref / p["entry_price"] - 1) * 100, 2)
            risk = p["entry_price"] - p["stop"]
            p["r_multiple"] = round((ref - p["entry_price"]) / risk, 2) if risk > 0 else None
    wins = [p for p in closed if p["exit_price"] > p["entry_price"]]
    scan = None
    if last_run:
        r = last_run[0]
        scan = {"ran_at": r["ran_at"], "stocks_open": bool(r["stocks_open"]),
                "checked": json.loads(r["checked_json"] or "[]")[:12], "flagged": json.loads(r["flagged_json"] or "[]"),
                "errors": json.loads(r["errors_json"] or "[]")}
    open_pos = [p for p in positions if p["status"] == "OPEN"]
    return {
        "enabled": config.DESK_ENABLED, "has_run": bool(last_run), "scan": scan, "ideas": ideas,
        "positions": positions,
        "stats": {"cap": config.DESK_SLEEVE_EXPOSURE, "exposure": round(sum(p["notional"] for p in open_pos), 2),
                  "open_positions": len(open_pos), "closed": len(closed), "wins": len(wins),
                  "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
                  "avg_r": round(sum(p.get("r_multiple") or 0 for p in closed) / len(closed), 2) if closed else None,
                  **pnl(),
                  "verdicts": {v: sum(1 for i in rows("SELECT verdict FROM desk_ideas") if i["verdict"] == v)
                               for v in ("BUY", "WAIT", "SKIP", "BLOCKED")}},
        "rules": {"min_rel_volume": config.DESK_MIN_REL_VOLUME, "min_reward_risk": config.DESK_MIN_REWARD_RISK,
                  "notional": config.DESK_NOTIONAL, "review_days": config.DESK_REVIEW_DAYS,
                  "trail_atr": config.DESK_TRAIL_ATR, "rotation_conviction": config.DESK_ROTATION_MIN_CONVICTION,
                  "rotation_held_days": config.DESK_ROTATION_MIN_HELD_DAYS,
                  "max_loss": config.DESK_MAX_LOSS, "test_start": config.DESK_TEST_START},
        "last_run": json.loads(get_meta("last_run") or "null"),
    }
