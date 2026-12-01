"""封盒选片的领域测试：逐偏差对穷举对拍。"""

from app.domain import (
    box_fits,
    box_spread,
    feasible_biases,
    heftiest_box_set,
    remaining_thickness_range,
)

COUPON1 = dict(cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640)
COUPON2 = dict(cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1555, measured_hi=1595)
COUPON2_TIGHT = dict(cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1575, measured_hi=1585)


def _piece(no, h=2000, d=1560, l=360, nA=10, nB=5, s0=1515):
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


def _brute_thickness(piece, pair):
    bA, bB = pair
    r0 = piece["setting_total_used"] + piece["cuts_a_done"] * bA + piece["cuts_b_done"] * bB
    return piece["initial_thickness"] - r0


def _brute_spread(pieces, feasible):
    """逐偏差对计算：每组偏差下盒内最厚-最薄，取最大。"""
    worst = 0
    for pair in feasible:
        ts = [_brute_thickness(p, pair) for p in pieces]
        worst = max(worst, max(ts) - min(ts))
    return worst


def test_remaining_thickness_range_matches_each_pair():
    feasible = feasible_biases([COUPON1, COUPON2])
    for piece in (_piece(1), _piece(2, h=2010, nA=5, nB=10), _piece(3, h=1980, s0=1620)):
        values = [_brute_thickness(piece, pair) for pair in feasible]
        assert remaining_thickness_range(piece, feasible) == (min(values), max(values))


def test_box_spread_matches_brute_force_over_every_pair():
    feasible = feasible_biases([COUPON1, COUPON2])
    pieces = [_piece(1), _piece(2, h=2010, nA=5, nB=10), _piece(3, h=2020, s0=1490)]
    assert box_spread(pieces, feasible) == _brute_spread(pieces, feasible)
    for delta in range(40, 90):
        assert box_fits(pieces, feasible, delta) == (_brute_spread(pieces, feasible) <= delta)


def test_selection_is_maximal_and_respects_every_pair():
    feasible = feasible_biases([COUPON1, COUPON2])
    near = [_piece(1, h=2000), _piece(2, h=2010), _piece(3, h=2020)]
    outlier = _piece(4, h=2020, nA=5, nB=10)  # 与 1~3 偏差较大
    assert box_spread(near, feasible) <= 60
    chosen = heftiest_box_set(near + [outlier], feasible, 60)
    assert [p["piece_no"] for p in chosen] == [1, 2, 3]
    # 选出的整盒在每一组可行偏差下都满足上限
    assert all(
        max(_brute_thickness(p, pair) for p in chosen)
        - min(_brute_thickness(p, pair) for p in chosen)
        <= 60
        for pair in feasible
    )


def test_selection_tie_breaks_by_candidate_order():
    feasible = feasible_biases([COUPON1, COUPON2])
    a = _piece(1, h=2000)
    b = _piece(2, h=2000)
    c = _piece(3, h=2000)
    chosen = heftiest_box_set([a, b, c], feasible, 10)
    assert [p["piece_no"] for p in chosen] == [1, 2, 3]
    chosen = heftiest_box_set([c, a, b], feasible, 0)
    assert [p["piece_no"] for p in chosen] == [3, 1, 2]


def test_selection_needs_at_least_two_pieces():
    feasible = feasible_biases([COUPON1, COUPON2])
    assert heftiest_box_set([], feasible, 10) is None
    assert heftiest_box_set([_piece(1), _piece(2, h=2100)], feasible, 10) is None
    assert heftiest_box_set([_piece(1)], feasible, 10) is None
    # 放宽到能容下两片时就成盒
    assert [p["piece_no"] for p in heftiest_box_set(
        [_piece(1), _piece(2, h=2100)], feasible, 300
    )] == [1, 2]


def test_snapshot_calibration_changes_box_feasibility():
    loose = feasible_biases([COUPON1, COUPON2])
    tight = feasible_biases([COUPON1, COUPON2_TIGHT])
    pair = [_piece(1), _piece(2, nA=5, nB=10)]
    assert box_spread(pair, loose) == 70
    assert box_spread(pair, tight) == 45
    assert heftiest_box_set(pair, loose, 60) is None
    assert [p["piece_no"] for p in heftiest_box_set(pair, tight, 60)] == [1, 2]


def test_gap_is_directional():
    """T_i - T_j 的最大值与 T_j - T_i 的最大值不是相反数，须分行计算。"""
    feasible = feasible_biases([COUPON1, COUPON2])
    from app.domain import _max_thickness_gap

    # 同初厚同设定，已走刀系数不同 → 各组偏差下谁厚谁薄会互换
    a, b = _piece(1, nA=10, nB=5), _piece(2, nA=10, nB=10, h=2000, s0=1515)
    gap_ab = _max_thickness_gap(a, b, feasible)
    gap_ba = _max_thickness_gap(b, a, feasible)
    assert gap_ab > 0 and gap_ba > 0
    assert box_spread([a, b], feasible) == max(gap_ab, gap_ba)
