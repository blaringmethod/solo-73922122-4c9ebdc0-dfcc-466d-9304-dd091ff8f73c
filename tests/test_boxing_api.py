"""备片封盒 API 测试：选片、不占片、同片一次、快照、并发按单串行。"""

import threading
import time

import pytest

from app import boxing
from app.domain import feasible_biases, remaining_thickness_range

COUPON1 = dict(cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640)
COUPON2 = dict(cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1555, measured_hi=1595)
COUPON2_TIGHT = dict(cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1575, measured_hi=1585)


def piece(no, h=2000, d=1560, l=360, nA=10, nB=5, s0=1515):
    return dict(
        piece_no=no,
        initial_thickness=h,
        scratch_depth=d,
        min_final_thickness=l,
        cuts_a_done=nA,
        cuts_b_done=nB,
        setting_total_used=s0,
        next_head="B",
    )


GOOD = [piece(1), piece(2), piece(3)]  # H=2000，厚差 0
OFFSET = piece(4, h=1990)  # 偏薄 10
NEXT_CUT = piece(5, d=1700, l=150)  # 下一刀，非可验收
PAUSE = piece(6, l=500)  # 暂停


def _order(c, pieces):
    r = c.post("/orders", json={"pieces": pieces})
    assert r.status_code == 201
    return r.json()


def _box(c, order_id, nos, delta):
    return c.post(
        "/boxes",
        json={"order_id": order_id, "piece_nos": nos, "max_thickness_delta": delta},
    )


def test_box_returns_box_and_piece_numbers(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1, h=2000), piece(2, h=2010), piece(3, h=2020)])
    assert order["status"] == "ACCEPTABLE"

    r = _box(c, order["order_id"], [1, 2, 3], 60)
    assert r.status_code == 201
    body = r.json()
    assert body["box_id"] == 1
    assert body["piece_nos"] == [1, 2, 3]
    assert body["piece_count"] == 3
    assert body["reason"] == "BOXED"
    assert body["box_spread"] <= 60

    # 盒号可再查
    assert c.get(f"/boxes/{body['box_id']}").json()["piece_nos"] == [1, 2, 3]
    # 厚差逐组核验：与领域层独立穷举一致
    feasible = feasible_biases([COUPON1, COUPON2])
    ranges = body["remaining_thickness_ranges"]
    assert ranges["1"] == list(remaining_thickness_range(piece(1), feasible))
    assert ranges["2"] == list(remaining_thickness_range(piece(2, h=2010), feasible))


def test_only_acceptable_unboxed_pieces_are_candidates(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1), piece(2), NEXT_CUT, PAUSE])
    r = _box(c, order["order_id"], [1, 2, 5, 6], 40)
    assert r.status_code == 201
    assert r.json()["piece_nos"] == [1, 2]
    assert r.json()["candidate_count"] == 2

    # 只给不可验收/暂停片 → 空结果，不占片
    r = _box(c, order["order_id"], [5, 6], 40)
    assert r.status_code == 200
    body = r.json()
    assert body["box_id"] is None and body["piece_nos"] == []
    assert body["reason"] == "NO_FEASIBLE_BOX"
    assert body["not_acceptable_piece_nos"] == [5, 6]
    assert body["candidate_count"] == 0


def test_box_uses_original_order_snapshot(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    cid2 = c.post("/coupons", json=COUPON2).json()["id"]
    # 校准宽（26 对）时建单：两片厚差 70
    loose_order = _order(c, [piece(1), piece(2, nA=5, nB=10)])
    assert loose_order["feasible_count"] == 26
    assert _box(c, loose_order["order_id"], [1, 2], 60).json()["box_id"] is None

    # 收窄试片后重新建单：同两片厚差变 45，可封盒
    assert c.put(f"/coupons/{cid2}", json=COUPON2_TIGHT).status_code == 200
    tight_order = _order(c, [piece(1), piece(2, nA=5, nB=10)])
    assert tight_order["feasible_count"] == 6
    body = _box(c, tight_order["order_id"], [1, 2], 60).json()
    assert body["box_id"] == 1 and body["box_spread"] == 45

    # 旧单依旧按建单快照判定（26 对）→ 仍然不成盒
    assert _box(c, loose_order["order_id"], [1, 2], 60).json()["box_id"] is None


def test_same_piece_can_enter_only_one_box(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    # 4 号可验收但厚 40，与 1~3 的厚差 80 > 60；1~3 恰为片数最多的一组
    order = _order(c, [piece(1), piece(2), piece(3), piece(4, d=1560, l=400, nA=5, nB=10)])
    first = _box(c, order["order_id"], [1, 2, 3, 4], 60).json()
    assert first["piece_nos"] == [1, 2, 3]

    second = _box(c, order["order_id"], [1, 2, 3, 4], 60).json()
    assert second["box_id"] is None
    assert second["already_boxed_piece_nos"] == [1, 2, 3]
    assert second["not_acceptable_piece_nos"] == []
    assert second["candidate_count"] == 1  # 只剩 4 号可验收片

    # 已入盒的片不会再被任何一盒占用
    assert _box(c, order["order_id"], [1, 2, 3], 60).json()["candidate_count"] == 0


def test_box_requires_at_least_two_and_leaves_pieces_untouched(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1)])
    body = _box(c, order["order_id"], [1], 40).json()
    assert body["box_id"] is None and body["reason"] == "NO_FEASIBLE_BOX"
    # 单片之后与另一片一起仍能入盒，说明失败没占片
    order2 = _order(c, [piece(1)])
    order3 = _order(c, [piece(1)])  # 另一单同片号不冲突
    r = _box(c, order2["order_id"], [], 40)
    assert r.status_code == 422  # 候选片号至少一个

    # 同单两片超上限 → 空结果；放宽后可入盒，证明之前未写入
    two = _order(c, [piece(1), piece(2, h=2100)])
    assert _box(c, two["order_id"], [1, 2], 20).json()["box_id"] is None
    assert _box(c, two["order_id"], [1, 2], 300).json()["box_id"] is not None


def test_unknown_and_duplicate_piece_numbers(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1), piece(2)])
    body = _box(c, order["order_id"], [1, 2, 99], 40).json()
    assert body["box_id"] == 1
    assert body["candidate_count"] == 2
    # 新单里凑两片、其中一片厚差超限 → 空结果并解释缺口
    tight = _order(c, [piece(1), piece(2, h=2100)])
    bad = _box(c, tight["order_id"], [1, 2, 99], 20).json()
    assert bad["box_id"] is None
    assert bad["unknown_piece_nos"] == [99]

    assert _box(c, order["order_id"], [1, 1, 2], 40).status_code == 422
    assert _box(c, order["order_id"], list(range(1, 14)), 40).status_code == 422
    assert _box(c, 999, [1, 2], 40).status_code == 404
    assert c.get("/boxes/999").status_code == 404


def test_validation_of_box_request(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    order = _order(c, [piece(1), piece(2)])
    assert _box(c, order["order_id"], [1, 2], -1).status_code == 422
    assert _box(c, order["order_id"], [], 10).status_code == 422
    # 上限可以是 0：完全同厚的两片可入盒
    assert _box(c, order["order_id"], [1, 2], 0).json()["piece_nos"] == [1, 2]


def test_box_after_order_status_pause_still_uses_acceptable_pieces(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1), piece(2), PAUSE])
    assert order["status"] == "PAUSE"  # 整单 PAUSE，但 1、2 本身可验收
    body = _box(c, order["order_id"], [1, 2, 6], 40).json()
    assert body["piece_nos"] == [1, 2]
    assert body["not_acceptable_piece_nos"] == [6]

    # 单内可验收片被用完后，再请求只剩暂停片 → 空结果并解释
    empty = _box(c, order["order_id"], [6], 40).json()
    assert empty["box_id"] is None
    assert empty["not_acceptable_piece_nos"] == [6]


def test_concurrent_boxes_on_same_order_serialized_per_order(client, monkeypatch):
    """同一单并发封盒：先到者整盒入账，后到者按剩余片重选或返回空，不重复占片。"""
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1), piece(2), piece(3), piece(4, h=1990)])
    order_id = order["order_id"]

    gate = threading.Event()
    entered = threading.Event()
    calls = []

    def slow_verify(oid):
        calls.append(oid)
        entered.set()
        gate.wait(timeout=5)

    monkeypatch.setattr(boxing, "_verify_hook", slow_verify)

    def first():
        return _box(c, order_id, [1, 2, 3, 4], 20)

    def second():
        entered.wait(timeout=5)
        time.sleep(0.05)
        return _box(c, order_id, [1, 2, 3, 4], 20)

    results = {}
    t1 = threading.Thread(target=lambda: results.setdefault("a", first()))
    t2 = threading.Thread(target=lambda: results.setdefault("b", second()))
    t1.start(); t2.start()
    entered.wait(timeout=5)
    time.sleep(0.05)
    gate.set()
    t1.join(); t2.join()
    monkeypatch.setattr(boxing, "_verify_hook", None)

    bodies = [results["a"].json(), results["b"].json()]
    boxed = [b for b in bodies if b["box_id"] is not None]
    empty = [b for b in bodies if b["box_id"] is None]
    assert len(boxed) == 1 and len(empty) == 1
    assert boxed[0]["piece_count"] >= 2
    # 无片重复入盒
    all_nos = [no for b in bodies for no in b["piece_nos"]]
    assert len(all_nos) == len(set(all_nos))
    rows = c.get(f"/orders/{order_id}").json()["pieces"]
    assert len(rows) == 4


def test_other_order_not_blocked_while_one_order_verifies(client, monkeypatch):
    """A 单在核对厚差时，B 单的封盒仍能办完。"""
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order_a = _order(c, [piece(1), piece(2), piece(3)])
    order_b = _order(c, [piece(1), piece(2), piece(3)])

    gate = threading.Event()
    entered = threading.Event()

    def slow_verify(oid):
        if oid == order_a["order_id"]:
            entered.set()
            gate.wait(timeout=5)

    def slow_after_write(oid):
        if oid == order_a["order_id"]:
            entered.set()
            gate.wait(timeout=5)

    monkeypatch.setattr(boxing, "_verify_hook", slow_verify)
    monkeypatch.setattr(boxing, "_after_write_hook", slow_after_write)
    result_a = {}

    def book_a():
        result_a["r"] = _box(c, order_a["order_id"], [1, 2, 3], 60)

    ta = threading.Thread(target=book_a)
    ta.start()
    assert entered.wait(timeout=5)

    start = time.perf_counter()
    rb = _box(c, order_b["order_id"], [1, 2, 3], 60)
    elapsed = time.perf_counter() - start
    gate.set()
    ta.join()
    monkeypatch.setattr(boxing, "_verify_hook", None)
    monkeypatch.setattr(boxing, "_after_write_hook", None)

    assert rb.status_code == 201, rb.json()
    assert rb.json()["piece_nos"] == [1, 2, 3]
    assert elapsed < 2.0  # 未被 A 单的核对阻塞
    assert result_a["r"].status_code == 201


def test_concurrent_same_piece_across_process_style_conflict_is_not_written(client):
    """落库复核发现片号已被占用时整盒不落库，先写者保留。"""
    c, database = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2)
    order = _order(c, [piece(1), piece(2), piece(3)])
    order_id = order["order_id"]

    # 直接模拟「另一个进程已经占了片 1、2」
    assert database.create_box(order_id, 60, [1, 2]) == 1
    body = _box(c, order_id, [1, 2, 3], 60).json()
    assert body["box_id"] is None
    assert body["already_boxed_piece_nos"] == [1, 2]
    assert body["candidate_count"] == 1
    # 仅占片 1、2 的盒是唯一一盒，片 3 未入盒
    assert c.get("/boxes/1").json()["piece_nos"] == [1, 2]
    rows = database.list_order_pieces_for_boxes()
    assert any(r["piece_no"] == 3 and not r["boxed"] for r in rows)
