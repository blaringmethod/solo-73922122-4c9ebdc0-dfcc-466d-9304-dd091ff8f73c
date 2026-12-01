"""API 全流程测试：登记、拒绝、更正前后设定范围、一单多片、快照一致性。"""

import json

COUPON1 = dict(
    cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640
)
COUPON2 = dict(
    cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1555, measured_hi=1595
)
COUPON2_TIGHT = dict(
    cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1575, measured_hi=1585
)
IMPOSSIBLE = dict(
    cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1715, measured_hi=1715
)

# 演示片：H=2000, D=1700, L=150（M=1850），已走 10A+5B/设定 1515，下一刀 B
PIECE = dict(
    piece_no=1,
    initial_thickness=2000,
    scratch_depth=1700,
    min_final_thickness=150,
    cuts_a_done=10,
    cuts_b_done=5,
    setting_total_used=1515,
    next_head="B",
)
# 已可验收片：当前总去料 [1595,1635] ⊂ [D=1590, M=1650]（窄校准下）
ACCEPT_PIECE = dict(
    piece_no=2,
    initial_thickness=2000,
    scratch_depth=1590,
    min_final_thickness=350,
    cuts_a_done=10,
    cuts_b_done=5,
    setting_total_used=1515,
    next_head="B",
)
# 暂停片：M=1500 < D=1700
PAUSE_PIECE = dict(
    piece_no=3,
    initial_thickness=2000,
    scratch_depth=1700,
    min_final_thickness=500,
    cuts_a_done=10,
    cuts_b_done=5,
    setting_total_used=1515,
    next_head="B",
)


def test_full_flow_correction_before_after(client):
    c, _ = client

    # 登记两张试片
    assert c.post("/coupons", json=COUPON1).status_code == 201
    cid2 = c.post("/coupons", json=COUPON2).json()["id"]

    cal = c.get("/calibration").json()
    assert cal["feasible"] and cal["feasible_count"] == 26

    # 更正前核算：下一刀设定 [107,207]
    r = c.post("/orders", json={"pieces": [PIECE]})
    assert r.status_code == 201
    before = r.json()
    assert before["status"] == "NEXT_CUT"
    assert before["pieces"][0]["result"]["setting_range"] == [107, 207]
    order_before = before["order_id"]

    # 矛盾试片登记被退回，原记录保留
    r = c.post("/coupons", json=IMPOSSIBLE)
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "REJECTED_INFEASIBLE"
    assert len(c.get("/coupons").json()) == 2

    # 更正第二张试片（区间收窄），可行偏差从 26 缩到 6
    r = c.put(f"/coupons/{cid2}", json=COUPON2_TIGHT)
    assert r.status_code == 200
    assert c.get("/calibration").json()["feasible_count"] == 6

    # 更正后核算：设定范围放宽到 [101,213]
    r = c.post("/orders", json={"pieces": [PIECE]})
    after = r.json()
    assert after["pieces"][0]["result"]["setting_range"] == [101, 213]

    # 旧单快照不变：同单结果仍用更正前那份已入账读数（26 个偏差对）
    old = c.get(f"/orders/{order_before}").json()
    assert old["feasible_count"] == 26
    assert old["coupon_snapshot"][1]["measured_lo"] == 1555
    assert old["pieces"][0]["result"]["setting_range"] == [107, 207]

    # 新单快照是收窄后的读数
    assert after["coupon_snapshot"][1]["measured_lo"] == 1575


def test_correction_rollback_keeps_record(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    cid2 = c.post("/coupons", json=COUPON2).json()["id"]

    # 把第二张改成矛盾值 → 409，库中仍是旧值
    r = c.put(f"/coupons/{cid2}", json=IMPOSSIBLE)
    assert r.status_code == 409
    rows = c.get("/coupons").json()
    assert rows[1]["measured_lo"] == COUPON2["measured_lo"]
    assert c.get("/calibration").json()["feasible_count"] == 26

    # 改不存在的试片 → 404
    assert c.put("/coupons/999", json=COUPON2_TIGHT).status_code == 404


def test_multi_piece_order_shared_calibration(client):
    c, _ = client
    c.post("/coupons", json=COUPON1)
    c.post("/coupons", json=COUPON2_TIGHT)

    r = c.post("/orders", json={"pieces": [PIECE, ACCEPT_PIECE, PAUSE_PIECE]})
    assert r.status_code == 201
    body = r.json()
    # 三片共用同一份校准（6 个可行偏差对），且各自结果与单片核算一致
    assert body["feasible_count"] == 6
    statuses = [p["result"]["status"] for p in body["pieces"]]
    assert statuses == ["NEXT_CUT", "ACCEPTABLE", "PAUSE"]
    # 单状态汇总：含 PAUSE → 整单 PAUSE
    assert body["status"] == "PAUSE"
    assert body["pieces"][0]["result"]["setting_range"] == [101, 213]
    assert body["pieces"][2]["result"]["reason"]

    # 全可验收单
    r = c.post("/orders", json={"pieces": [ACCEPT_PIECE]})
    assert r.json()["status"] == "ACCEPTABLE"

    # 全为下一刀的单 → NEXT_CUT
    r = c.post("/orders", json={"pieces": [PIECE]})
    assert r.json()["status"] == "NEXT_CUT"


def test_validation_errors(client):
    c, _ = client
    # 刀数为 0
    assert c.post("/coupons", json=dict(COUPON1, cuts_a=0, cuts_b=0)).status_code == 422
    # 设定总量低于 101*刀数
    assert c.post("/coupons", json=dict(COUPON1, setting_total=1000)).status_code == 422
    # 区间反向
    bad = dict(COUPON1, measured_lo=1700, measured_hi=1600)
    assert c.post("/coupons", json=bad).status_code == 422
    # 划痕超过初厚
    bad_piece = dict(PIECE, scratch_depth=9999)
    assert c.post("/orders", json={"pieces": [bad_piece]}).status_code == 422
    # piece_no 重复
    r = c.post("/orders", json={"pieces": [PIECE, dict(PIECE, piece_no=1)]})
    assert r.status_code == 422
    # 空单
    assert c.post("/orders", json={"pieces": []}).status_code == 422


def test_order_uses_full_domain_without_coupons(client):
    c, _ = client
    # 空库：偏差域全集 40401 个偏差对，仍可核算（结果通常是 PAUSE）
    r = c.post("/orders", json={"pieces": [PIECE]})
    assert r.status_code == 201
    assert r.json()["feasible_count"] == 201 * 201


def test_order_blocked_when_calibration_infeasible(client):
    c, database = client
    database.insert_coupon(
        dict(cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640)
    )
    database.insert_coupon(
        dict(cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1715, measured_hi=1715)
    )
    r = c.post("/orders", json={"pieces": [PIECE]})
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "NO_FEASIBLE_BIAS"
    # 删除矛盾试片后恢复
    cid = c.get("/coupons").json()[1]["id"]
    assert c.delete(f"/coupons/{cid}").status_code == 200
    assert c.post("/orders", json={"pieces": [PIECE]}).status_code == 201


def test_delete_missing_returns_404(client):
    c, _ = client
    assert c.delete("/coupons/999").status_code == 404
    assert c.get("/orders/999").status_code == 404


def test_root_redirects_to_docs(client):
    c, _ = client
    r = c.get("/", follow_redirects=False)
    assert r.status_code in (307, 302)
    assert r.headers["location"] == "/docs"
