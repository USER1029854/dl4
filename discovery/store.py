"""Persistent state: monitor snapshots, change events, the promoted queue, the
instrumentation log, and the two feedback registers.

This is the memory that makes the standing monitor a monitor (diff against last
seen) and makes the pipeline measurable (log every promotion, backfill every
outcome). SQLite, single file, no external deps.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    target_key TEXT NOT NULL,
    kind       TEXT NOT NULL,          -- impl | codehash | admin | param:<name>
    value      TEXT,
    block      INTEGER,
    ts         REAL,
    PRIMARY KEY (target_key, kind)
);
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL,
    target_key TEXT,
    selector   TEXT,
    kind       TEXT,
    old        TEXT,
    new        TEXT,
    block      INTEGER,
    note       TEXT,
    consumed   INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS queue (
    target_key TEXT PRIMARY KEY,
    ts         REAL,
    rank       INTEGER,
    ev_usd     REAL,
    selector   TEXT,
    cost_usd   REAL,
    dup_risk   REAL,
    status     TEXT DEFAULT 'queued',
    dossier    TEXT
);
CREATE TABLE IF NOT EXISTS instrumentation (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            REAL,
    target_key    TEXT,
    protocol      TEXT,
    selector      TEXT,
    dup_risk      REAL,
    cost_est_usd  REAL,
    ev_usd        REAL,
    -- downstream outcomes (backfilled by `outcome`) --
    actual_cost_usd REAL,
    anomaly_found INTEGER,
    cleared_gate  INTEGER,
    submitted     INTEGER,
    paid          INTEGER,
    duplicate     INTEGER,
    payout_usd    REAL,
    notes         TEXT
);
CREATE TABLE IF NOT EXISTS rebuttal_register (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL,
    shape      TEXT,       -- the vulnerability shape that keeps almost working
    guard      TEXT,       -- the specific guard that kept killing it
    target_key TEXT,
    note       TEXT
);
CREATE TABLE IF NOT EXISTS dormant_register (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           REAL,
    target_key   TEXT,
    path         TEXT,      -- the live-but-switched-off code path
    switch_param TEXT,      -- the parameter/flag that gates it
    precondition TEXT,      -- what must flip to make it live
    armed        INTEGER DEFAULT 1,
    note         TEXT
);
CREATE TABLE IF NOT EXISTS known_good_hashes (
    codehash TEXT PRIMARY KEY,
    label    TEXT
);
"""


def _now() -> float:
    return time.time()


class Store:
    def __init__(self, path: str | Path | None = None):
        if path is None:
            path = Path(os.environ.get("DL4_STATE_DIR", "state")) / "discovery.sqlite"
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ---- snapshots (monitor memory) ----------------------------------------
    def get_snapshot(self, target_key: str, kind: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM snapshots WHERE target_key=? AND kind=?", (target_key, kind)
        ).fetchone()

    def set_snapshot(self, target_key: str, kind: str, value: str,
                     block: int | None = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO snapshots (target_key, kind, value, block, ts) "
            "VALUES (?,?,?,?,?)", (target_key, kind, value, block, _now()))
        self.db.commit()

    def observe(self, target_key: str, kind: str, value: str,
                block: int | None = None) -> tuple[bool, str | None]:
        """Record an observation; return (changed, old_value).

        First observation establishes a baseline and reports changed=False.
        """
        prev = self.get_snapshot(target_key, kind)
        old = prev["value"] if prev else None
        changed = prev is not None and old != value
        self.set_snapshot(target_key, kind, value, block)
        return changed, old

    def first_seen(self, target_key: str, tag: str, now: float | None = None) -> float:
        """Return the timestamp a (target, tag) was FIRST recorded, inserting now if new.

        Unlike observe(), this never overwrites --- it is how the monitor accumulates
        'how long has this bytecode been deployed unchanged', which duplicate-risk uses.
        """
        now = _now() if now is None else now
        kind = f"firstseen:{tag}"
        row = self.get_snapshot(target_key, kind)
        if row and row["value"]:
            try:
                return float(row["value"])
            except ValueError:
                pass
        self.set_snapshot(target_key, kind, str(now))
        return now

    def deployed_days(self, target_key: str, tag: str) -> float | None:
        row = self.get_snapshot(target_key, f"firstseen:{tag}")
        if not row or not row["value"]:
            return None
        try:
            return (_now() - float(row["value"])) / 86400.0
        except ValueError:
            return None

    # ---- events ------------------------------------------------------------
    def add_event(self, target_key: str, selector: str, kind: str,
                  old: str | None, new: str | None, block: int | None = None,
                  note: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO events (ts,target_key,selector,kind,old,new,block,note) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (_now(), target_key, selector, kind, old, new, block, note))
        self.db.commit()
        return cur.lastrowid

    def pending_events(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM events WHERE consumed=0 ORDER BY id").fetchall()

    def consume_events(self, ids: list[int]) -> None:
        self.db.executemany("UPDATE events SET consumed=1 WHERE id=?",
                            [(i,) for i in ids])
        self.db.commit()

    # ---- queue -------------------------------------------------------------
    def clear_queue(self) -> None:
        self.db.execute("DELETE FROM queue")
        self.db.commit()

    def upsert_queue(self, target_key: str, rank: int, ev_usd: float, selector: str,
                     cost_usd: float, dup_risk: float, dossier: dict,
                     status: str = "queued") -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO queue "
            "(target_key,ts,rank,ev_usd,selector,cost_usd,dup_risk,status,dossier) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (target_key, _now(), rank, ev_usd, selector, cost_usd, dup_risk, status,
             json.dumps(dossier)))
        self.db.commit()

    def get_queue(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM queue ORDER BY rank").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["dossier"] = json.loads(d["dossier"]) if d["dossier"] else {}
            out.append(d)
        return out

    # ---- instrumentation ---------------------------------------------------
    def log_promotion(self, target_key: str, protocol: str, selector: str,
                      dup_risk: float, cost_est_usd: float, ev_usd: float) -> int:
        cur = self.db.execute(
            "INSERT INTO instrumentation "
            "(ts,target_key,protocol,selector,dup_risk,cost_est_usd,ev_usd) "
            "VALUES (?,?,?,?,?,?,?)",
            (_now(), target_key, protocol, selector, dup_risk, cost_est_usd, ev_usd))
        self.db.commit()
        return cur.lastrowid

    def record_outcome(self, target_key: str, **fields) -> int:
        """Backfill downstream outcome onto the most recent promotion of a target."""
        row = self.db.execute(
            "SELECT id FROM instrumentation WHERE target_key=? ORDER BY id DESC LIMIT 1",
            (target_key,)).fetchone()
        allowed = {"actual_cost_usd", "anomaly_found", "cleared_gate", "submitted",
                   "paid", "duplicate", "payout_usd", "notes"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return 0
        if not row:  # promotion not logged; create a stub row
            cur = self.db.execute(
                "INSERT INTO instrumentation (ts,target_key,selector) VALUES (?,?,?)",
                (_now(), target_key, "(manual)"))
            self.db.commit()
            rid = cur.lastrowid
        else:
            rid = row["id"]
        cols = ", ".join(f"{k}=?" for k in sets)
        self.db.execute(f"UPDATE instrumentation SET {cols} WHERE id=?",
                        [*sets.values(), rid])
        self.db.commit()
        return rid

    def selector_stats(self) -> list[dict]:
        """Base rates per selector --- the whole point of instrumenting from run 1."""
        rows = self.db.execute("""
            SELECT selector,
                   COUNT(*)                         AS promoted,
                   SUM(COALESCE(anomaly_found,0))   AS anomalies,
                   SUM(COALESCE(cleared_gate,0))    AS cleared,
                   SUM(COALESCE(submitted,0))       AS submitted,
                   SUM(COALESCE(paid,0))            AS paid,
                   SUM(COALESCE(duplicate,0))       AS duplicates,
                   SUM(COALESCE(payout_usd,0))      AS payout,
                   SUM(COALESCE(actual_cost_usd,0)) AS spent,
                   AVG(dup_risk)                    AS avg_dup_risk
            FROM instrumentation GROUP BY selector ORDER BY paid DESC, promoted DESC
        """).fetchall()
        return [dict(r) for r in rows]

    # ---- registers ---------------------------------------------------------
    def add_rebuttal(self, shape: str, guard: str, target_key: str = "", note: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO rebuttal_register (ts,shape,guard,target_key,note) VALUES (?,?,?,?,?)",
            (_now(), shape, guard, target_key, note))
        self.db.commit()
        return cur.lastrowid

    def list_rebuttals(self) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM rebuttal_register ORDER BY id").fetchall()]

    def rebuttal_shape_counts(self, min_count: int = 2) -> list[dict]:
        """Shapes that recur across DISTINCT targets --- an unnamed vuln class."""
        rows = self.db.execute("""
            SELECT shape, guard,
                   COUNT(DISTINCT target_key) AS targets, COUNT(*) AS hits
            FROM rebuttal_register GROUP BY shape, guard
            HAVING targets >= ? ORDER BY targets DESC, hits DESC
        """, (min_count,)).fetchall()
        return [dict(r) for r in rows]

    def add_dormant(self, target_key: str, path: str, switch_param: str,
                    precondition: str = "", note: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO dormant_register (ts,target_key,path,switch_param,precondition,note) "
            "VALUES (?,?,?,?,?,?)",
            (_now(), target_key, path, switch_param, precondition, note))
        self.db.commit()
        return cur.lastrowid

    def list_dormant(self, armed_only: bool = False) -> list[dict]:
        q = "SELECT * FROM dormant_register"
        if armed_only:
            q += " WHERE armed=1"
        q += " ORDER BY id"
        return [dict(r) for r in self.db.execute(q).fetchall()]

    def dormant_for_target(self, target_key: str) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM dormant_register WHERE target_key=? AND armed=1", (target_key,)
        ).fetchall()]

    # ---- known-good hash cache --------------------------------------------
    def known_good_get(self, codehash: str) -> str | None:
        row = self.db.execute(
            "SELECT label FROM known_good_hashes WHERE codehash=?", (codehash,)).fetchone()
        return row["label"] if row else None

    def known_good_put(self, codehash: str, label: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO known_good_hashes (codehash,label) VALUES (?,?)",
            (codehash, label))
        self.db.commit()

    def known_good_all(self) -> dict[str, str]:
        return {r["codehash"]: r["label"]
                for r in self.db.execute("SELECT codehash,label FROM known_good_hashes").fetchall()}

    def close(self):
        self.db.close()
