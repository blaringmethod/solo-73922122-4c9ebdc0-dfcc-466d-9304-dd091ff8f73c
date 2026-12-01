"""领域纯计算单元测试（整数 μm）。

期望数值以对 201×201 偏差域的穷举为准，并对设定区间逐偏差对验证。
"""

from app.domain import (
    MIN_SETTING,
    coupon_holds,
    evaluate_piece,
    feasible_biases,
)

COUPON1 = dict(
    cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640
)
COUPON2 = dict(
    cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1555, measured_hi=1595
)
COUPON2_TIGHT = dict(
    cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1575, measured_hi=1585
)
# 与 COUPON1 矛盾：10*bA+5*bB 不可能同时 ∈[75,125] 且 =200
IMPOSSIBLE = dict(
    cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1715, measured_hi=1715
)


def _piece(**over):
    base = dict(
        piece_no=1,
        initial_thickness=2000,
        scratch_depth=1700,
        min_final_thickness=150,
        cuts_a_done=10,
        cuts_b_done=5,
        setting_total_used=1515,
        next_head="B",
    )
    base.update(over)
    return base


def _brute_force_range(piece, feasible):
    """独立穷举：返回能在所有可行偏差下磨净且保厚的设定闭区间（含 101 下限）。"""
    d = piece["scratch_depth"]
    m = piece["initial_thickness"] - piece["min_final_thickness"]
    head_idx = 0 if piece["next_head"] == "A" else 1
    good = []
    for s in range(MIN_SETTING, 5000):
        ok = True
        for bA, bB in feasible:
            r1 = (
                piece["setting_total_used"]
                + s
                + (piece["cuts_a_done"] + (1 if head_idx == 0 else 0)) * bA
                + (piece["cuts_b_done"] + (1 if head_idx == 1 else 0)) * bB
            )
            if not (d <= r1 <= m):
                ok = False
                break
        if ok:
            good.append(s)
    if not good:
        return None
    return [min(good), max(good)]


def test_bias_domain_size():
    pairs = feasible_biases([])  # 无试片时整个偏差域都可行
    assert len(pairs) == 201 * 201


def test_single_coupon_feasible_set():
    pairs = feasible_biases([COUPON1])
    assert len(pairs) == 1105
    for bA, bB in pairs:
        assert coupon_holds(COUPON1, bA, bB)
        assert 75 <= 10 * bA + 5 * bB <= 125
    # 线性组合边界点核验：5*15=75 与 5*25=125 在内，5*26=130 在外
    assert coupon_holds(COUPON1, 0, 15)
    assert coupon_holds(COUPON1, 0, 25)
    assert not coupon_holds(COUPON1, 0, 26)
    assert not coupon_holds(COUPON1, 0, 14)
    # 单张试片只约束线性组合，单头仍可触及偏差域边界
    bas = [p[0] for p in pairs]
    bbs = [p[1] for p in pairs]
    assert (min(bas), max(bas)) == (-42, 62)
    assert (min(bbs), max(bbs)) == (-100, 100)


def test_two_coupons_intersection():
    pairs = feasible_biases([COUPON1, COUPON2])
    assert len(pairs) == 26
    for bA, bB in pairs:
        assert 75 <= 10 * bA + 5 * bB <= 125
        assert 40 <= 4 * bA + 11 * bB <= 80


def test_tightened_coupon_shrinks_set():
    loose = feasible_biases([COUPON1, COUPON2])
    tight = feasible_biases([COUPON1, COUPON2_TIGHT])
    assert len(tight) == 6
    assert set(tight) < set(loose)


def test_infeasible_combination():
    assert feasible_biases([COUPON1, IMPOSSIBLE]) == []


def test_acceptable_piece():
    feasible = feasible_biases([COUPON1, COUPON2_TIGHT])
    # 已走刀 10A+5B，总去料在 [1595,1635]；D=1590, M=1650 全覆盖
    out = evaluate_piece(
        _piece(scratch_depth=1590, min_final_thickness=350), feasible
    )
    assert out["status"] == "ACCEPTABLE"
    assert out["current_removal_range"] == [1595, 1635]


def test_next_cut_range_matches_brute_force_both_heads():
    loose = feasible_biases([COUPON1, COUPON2])
    tight = feasible_biases([COUPON1, COUPON2_TIGHT])
    for feasible in (loose, tight):
        for head in ("A", "B"):
            piece = _piece(next_head=head)
            out = evaluate_piece(piece, feasible)
            assert out["status"] == "NEXT_CUT"
            assert out["setting_range"] == _brute_force_range(piece, feasible)
            # 区间内每个整数设定逐偏差对成立
            lo, hi = out["setting_range"]
            for s in range(lo, hi + 1):
                for bA, bB in feasible:
                    r1 = (
                        1515 + s + (11 if head == "A" else 10) * bA
                        + (5 if head == "A" else 6) * bB
                    )
                    assert 1700 <= r1 <= 1850


def test_demo_ranges_before_and_after_correction():
    # 更正前（宽校准，26 个偏差对）：B 头下一刀 [107,207]
    loose = feasible_biases([COUPON1, COUPON2])
    assert evaluate_piece(_piece(), loose)["setting_range"] == [107, 207]
    # 更正后（窄校准，6 个偏差对）：范围放宽为 [101,213]
    tight = feasible_biases([COUPON1, COUPON2_TIGHT])
    r_tight = evaluate_piece(_piece(), tight)["setting_range"]
    assert r_tight == [101, 213]
    r_loose = evaluate_piece(_piece(), loose)["setting_range"]
    assert r_tight[0] <= r_loose[0] and r_tight[1] >= r_loose[1]


def test_pause_when_cap_below_scratch():
    feasible = feasible_biases([COUPON1, COUPON2])
    # M=1500 < D=1700，任何一刀都无法同时磨净保厚
    out = evaluate_piece(_piece(min_final_thickness=500), feasible)
    assert out["status"] == "PAUSE"
    assert "暂停" in out["reason"]
    assert out["candidate_setting_lower"] > out["candidate_setting_upper"]
    assert _brute_force_range(_piece(min_final_thickness=500), feasible) is None


def test_min_setting_floor_drives_pause():
    # 偏差域全集；理论需要的设定小于 101 才不顶穿上限 → 被 101 下限逼停
    feasible = feasible_biases([])
    piece = _piece(scratch_depth=1565, min_final_thickness=400)  # M=1600
    out = evaluate_piece(piece, feasible)
    assert out["status"] == "PAUSE"
    assert _brute_force_range(piece, feasible) is None
