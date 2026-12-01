"""SQLite 持久化层。

表：
- coupons  同批试片（每张登记两头刀数、设定总量、实测总去料闭区间）
- orders   核算单（保存核算时入账读数快照，同单结果共用同一份校准结果）
- order_pieces  单内各片的输入与结果
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "reground.db"

_lock = threading.RLock()


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with _lock, get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS coupons (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id      TEXT NOT NULL DEFAULT 'default',
                cuts_a        INTEGER NOT NULL,
                cuts_b        INTEGER NOT NULL,
                setting_total INTEGER NOT NULL,
                measured_lo   INTEGER NOT NULL,
                measured_hi   INTEGER NOT NULL,
                created_at    TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS orders (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                status          TEXT NOT NULL,
                created_at      TEXT NOT NULL DEFAULT (datetime('now')),
                coupon_snapshot TEXT NOT NULL,
                feasible_count  INTEGER NOT NULL,
                feasible_pairs  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_pieces (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id              INTEGER NOT NULL REFERENCES orders(id),
                piece_no              INTEGER NOT NULL,
                initial_thickness     INTEGER NOT NULL,
                scratch_depth         INTEGER NOT NULL,
                min_final_thickness   INTEGER NOT NULL,
                cuts_a_done           INTEGER NOT NULL,
                cuts_b_done           INTEGER NOT NULL,
                setting_total_used    INTEGER NOT NULL,
                next_head             TEXT NOT NULL,
                result                TEXT NOT NULL,
                UNIQUE(order_id, piece_no)
            );
            """
        )


def list_coupons(batch_id: str = "default") -> list[dict]:
    with _lock, get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM coupons WHERE batch_id = ? ORDER BY id", (batch_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def insert_coupon(data: dict, batch_id: str = "default") -> dict:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO coupons
               (batch_id, cuts_a, cuts_b, setting_total, measured_lo, measured_hi)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                batch_id,
                data["cuts_a"],
                data["cuts_b"],
                data["setting_total"],
                data["measured_lo"],
                data["measured_hi"],
            ),
        )
        row = conn.execute("SELECT * FROM coupons WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_coupon(coupon_id: int, data: dict) -> dict | None:
    with _lock, get_conn() as conn:
        exists = conn.execute("SELECT id FROM coupons WHERE id = ?", (coupon_id,)).fetchone()
        if exists is None:
            return None
        conn.execute(
            """UPDATE coupons SET cuts_a=?, cuts_b=?, setting_total=?,
                  measured_lo=?, measured_hi=?, updated_at=datetime('now')
               WHERE id=?""",
            (
                data["cuts_a"],
                data["cuts_b"],
                data["setting_total"],
                data["measured_lo"],
                data["measured_hi"],
                coupon_id,
            ),
        )
        row = conn.execute("SELECT * FROM coupons WHERE id = ?", (coupon_id,)).fetchone()
        return dict(row)


def delete_coupon(coupon_id: int) -> bool:
    with _lock, get_conn() as conn:
        cur = conn.execute("DELETE FROM coupons WHERE id = ?", (coupon_id,))
        return cur.rowcount > 0


def save_order(
    coupon_snapshot: list[dict],
    feasible_pairs: list[tuple[int, int]],
    pieces: list[dict],
    status: str,
) -> int:
    with _lock, get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO orders (status, coupon_snapshot, feasible_count, feasible_pairs)
               VALUES (?, ?, ?, ?)""",
            (
                status,
                json.dumps(coupon_snapshot, ensure_ascii=False),
                len(feasible_pairs),
                json.dumps(feasible_pairs),
            ),
        )
        order_id = cur.lastrowid
        for p in pieces:
            conn.execute(
                """INSERT INTO order_pieces
                   (order_id, piece_no, initial_thickness, scratch_depth,
                    min_final_thickness, cuts_a_done, cuts_b_done,
                    setting_total_used, next_head, result)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    order_id,
                    p["piece_no"],
                    p["initial_thickness"],
                    p["scratch_depth"],
                    p["min_final_thickness"],
                    p["cuts_a_done"],
                    p["cuts_b_done"],
                    p["setting_total_used"],
                    p["next_head"],
                    json.dumps(p["result"], ensure_ascii=False),
                ),
            )
        return order_id


def get_order(order_id: int) -> dict | None:
    with _lock, get_conn() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            return None
        out = dict(order)
        rows = conn.execute(
            "SELECT * FROM order_pieces WHERE order_id = ? ORDER BY piece_no", (order_id,)
        ).fetchall()
        out["pieces"] = []
        for r in rows:
            item = dict(r)
            item["result"] = json.loads(item["result"])
            out["pieces"].append(item)
        out["coupon_snapshot"] = json.loads(out["coupon_snapshot"])
        out["feasible_pairs"] = json.loads(out["feasible_pairs"])
        return out
