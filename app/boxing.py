"""备片封盒编排：按原单快照选片、落库时复核、按单串行。

规则
----
- 只用原单核算结果为 ACCEPTABLE 且尚未入盒的片作候选。
- 用原单落库时保存的可行偏差对，对每组偏差分别算各片剩余厚度；
  同一组偏差下盒内最厚与最薄的差都不得超过上限。
- 落库时以仍可用的片为准重选，片数最多的一组整盒入账；每盒至少两片。
- 同一单的同一片只能入盒一次；凑不成盒返回空结果，写入失败不占片。
- 按核算单分锁：一张单在核对厚差时，其他单的封盒照常办完。

并发要点：同一单的并发请求排队后，后到者按「此刻仍可用」的片重选
（重试最多 3 次）；不同单之间不共享任何锁，仅在 SQLite 的
BEGIN IMMEDIATE 内做毫秒级写入。
"""

from __future__ import annotations

import sqlite3
import threading

from . import database as db
from .domain import box_spread, heftiest_box_set, remaining_thickness_range

MIN_BOX_PIECES = 2

_locks: dict[int, threading.RLock] = {}
_locks_guard = threading.Lock()
_verify_hook = None  # 测试注入：模拟本单核对厚差耗时
_after_write_hook = None  # 测试注入：模拟本盒落库后核对厚差耗时


def _order_lock(order_id: int) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(order_id, threading.RLock())


def _empty(
    order_id: int,
    max_thickness_delta: int,
    candidates: int,
    message: str,
    reason: str,
    **extra,
) -> dict:
    return {
        "order_id": order_id,
        "box_id": None,
        "piece_nos": [],
        "piece_count": 0,
        "max_thickness_delta": max_thickness_delta,
        "candidate_count": candidates,
        "reason": reason,
        "message": message,
        **extra,
    }


def _available_candidates(order_id: int, piece_nos: list[int]) -> list[dict]:
    """原单中请求点名、判为可验收且尚未装盒的片（按原单片号顺序）。"""
    rows = db.list_order_pieces_for_boxes(order_id)
    wanted = set(piece_nos)
    return [
        r
        for r in rows
        if r["piece_no"] in wanted
        and r["result"]["status"] == "ACCEPTABLE"
        and not r["boxed"]
    ]


def _piece_report(order_id: int, piece_nos: list[int], chosen_nos: list[int] | None = None) -> dict:
    """按落库现状解释候选：单外片号、非可验收、已装盒、已可验收但未入选。"""
    rows = db.list_order_pieces_for_boxes(order_id)
    known = {r["piece_no"]: r for r in rows}
    chosen = set(chosen_nos or [])
    unknown = [no for no in piece_nos if no not in known]
    acceptable = [
        no for no in piece_nos if no in known and known[no]["result"]["status"] == "ACCEPTABLE"
    ]
    report = {
        "unknown_piece_nos": unknown,
        "not_acceptable_piece_nos": [
            no
            for no in piece_nos
            if no in known and known[no]["result"]["status"] != "ACCEPTABLE"
        ],
        "already_boxed_piece_nos": [no for no in acceptable if known[no]["boxed"]],
    }
    if chosen_nos is not None:
        report["skipped_piece_nos"] = [
            no for no in acceptable if not known[no]["boxed"] and no not in chosen
        ]
    return report


def _boxing_result(order_id: int, box_id: int, chosen: list[dict], feasible, delta: int,
                   candidates: int, piece_nos: list[int]) -> dict:
    return {
        "order_id": order_id,
        "box_id": box_id,
        "piece_nos": [p["piece_no"] for p in chosen],
        "piece_count": len(chosen),
        "max_thickness_delta": delta,
        "box_spread": box_spread(chosen, feasible),
        "remaining_thickness_ranges": {
            str(p["piece_no"]): list(remaining_thickness_range(p, feasible))
            for p in chosen
        },
        "candidate_count": candidates,
        "reason": "BOXED",
        "message": "整盒入账成功",
        **_piece_report(order_id, piece_nos, [p["piece_no"] for p in chosen]),
    }


def create_box(order_id: int, piece_nos: list[int], max_thickness_delta: int) -> dict:
    """为一张已存核算单封一盒。返回盒号与片号；凑不成或写入失败则空结果。

    空结果里 `unknown_piece_nos` / `not_acceptable_piece_nos` /
    `already_boxed_piece_nos` 说明候选缺口；未被选中的可验收片留在原单。
    """
    with _order_lock(order_id):
        if _verify_hook is not None:
            _verify_hook(order_id)
        order = db.get_order(order_id)
        if order is None:
            raise LookupError(order_id)

        feasible = [tuple(pair) for pair in order["feasible_pairs"]]
        candidates = _available_candidates(order_id, piece_nos)
        for _attempt in range(3):
            chosen = heftiest_box_set(
                candidates, feasible, max_thickness_delta, MIN_BOX_PIECES
            )
            if chosen is None:
                return _empty(
                    order_id,
                    max_thickness_delta,
                    len(candidates),
                    "候选片凑不成至少两片且每组偏差下厚差都在上限内的盒，未入账",
                    "NO_FEASIBLE_BOX",
                    **_piece_report(order_id, piece_nos),
                )

            chosen_nos = [p["piece_no"] for p in chosen]
            try:
                box_id = db.create_box(order_id, max_thickness_delta, chosen_nos)
            except sqlite3.IntegrityError:
                box_id = None
            if box_id is not None:
                if _after_write_hook is not None:
                    _after_write_hook(order_id)
                chosen_pieces = [p for p in candidates if p["piece_no"] in set(chosen_nos)]
                return _boxing_result(
                    order_id, box_id, chosen_pieces, feasible, max_thickness_delta,
                    len(candidates), piece_nos,
                )

            # 落库复核发现片号已被占用：整体事务未写入、未占片，按最新可用片重选
            candidates = _available_candidates(order_id, piece_nos)
        return _empty(
            order_id,
            max_thickness_delta,
            len(candidates),
            "落库复核反复发现片号已被占用，本盒未入账且未占片",
            "RACE_REJECTED",
            **_piece_report(order_id, piece_nos),
        )
