"""返磨核算纯计算模块。

约定（全部整数，单位微米 μm）
--------------------------------
- 每刀设定值 s >= 101；磨头 A/B 各有固定整数偏差 bA、bB ∈ [-100, 100]。
- 某刀实际去料 = 设定值 + 所选磨头偏差。
- 试片（coupon）登记：两头各走刀数、设定总量 S（各刀设定之和）、实测总去料
  闭区间 [lo, hi]。试片成立当且仅当存在偏差对 (bA, bB) 使
      lo <= S + kA*bA + kB*bB <= hi。
- 核算片：初厚 H、划痕深度 D、成品厚度下限 L；已走刀 nA、nB，已走刀的
  设定总量 S0，下一刀磨头 head。
  当前总去料 R0 = S0 + nA*bA + nB*bB；剩余厚度 = H - R0。
  * 磨净：R0 >= D
  * 保厚：H - R0 >= L，即 R0 <= H - L
  下一刀设定 s（>=101），下一刀后总去料 R1 = R0 + s + b_head。
"""

from __future__ import annotations

from typing import Iterable

BIAS_MIN = -100
BIAS_MAX = 100
MIN_SETTING = 101


def all_bias_pairs() -> Iterable[tuple[int, int]]:
    """全部候选偏差对 (bA, bB)，共 201*201 个。"""
    for ba in range(BIAS_MIN, BIAS_MAX + 1):
        for bb in range(BIAS_MIN, BIAS_MAX + 1):
            yield ba, bb


def coupon_holds(
    coupon: dict, bA: int, bB: int
) -> bool:
    """判断给定偏差对是否满足单张试片的实测闭区间。"""
    predicted = coupon["setting_total"] + coupon["cuts_a"] * bA + coupon["cuts_b"] * bB
    return coupon["measured_lo"] <= predicted <= coupon["measured_hi"]


def feasible_biases(coupons: list[dict]) -> list[tuple[int, int]]:
    """计算让全部已入账试片同时成立的偏差对集合（校准结果）。"""
    feasible: list[tuple[int, int]] = []
    for pair in all_bias_pairs():
        bA, bB = pair
        if all(coupon_holds(c, bA, bB) for c in coupons):
            feasible.append(pair)
    return feasible


def _extrema(
    feasible: list[tuple[int, int]], cA: int, cB: int, const: int
) -> tuple[int, int]:
    """线性函数 const + cA*bA + cB*bB 在可行偏差集合上的 (最小值, 最大值)。"""
    lo = hi = const + cA * feasible[0][0] + cB * feasible[0][1]
    for bA, bB in feasible[1:]:
        v = const + cA * bA + cB * bB
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    return lo, hi


def evaluate_piece(piece: dict, feasible: list[tuple[int, int]]) -> dict:
    """核算单片。

    返回：
      {"status": "ACCEPTABLE", ...}                      所有可行偏差下已磨净且保厚
      {"status": "NEXT_CUT", "setting_range": [lo, hi]}  下一刀整数设定闭区间
      {"status": "PAUSE", "reason": ...}                 无解，暂停返磨
    """
    nA = piece["cuts_a_done"]
    nB = piece["cuts_b_done"]
    s0 = piece["setting_total_used"]
    head = piece["next_head"]
    d = piece["scratch_depth"]
    m = piece["initial_thickness"] - piece["min_final_thickness"]  # 总去料上限

    # 当前总去料 R0 = s0 + nA*bA + nB*bB 的极值
    r0_min, r0_max = _extrema(feasible, nA, nB, s0)

    # 已在每一组可行偏差下同时满足磨净（R0>=D）与保厚（R0<=M）
    if r0_min >= d and r0_max <= m:
        return {
            "status": "ACCEPTABLE",
            "current_removal_range": [r0_min, r0_max],
            "scratch_depth": d,
            "removal_cap": m,
            "next_head": head,
        }

    # 下一刀后总去料 R1 = (s0 + s) + (nA + I(head=A))*bA + (nB + I(head=B))*bB
    cA = nA + (1 if head == "A" else 0)
    cB = nB + (1 if head == "B" else 0)
    # 对每个设定 s，R1 是 const=s0+s 加上同一组线性偏差项
    base_min, base_max = _extrema(feasible, cA, cB, 0)

    # 磨净（最坏情况：R1 最小也要 >= D）；保厚（最坏情况：R1 最大也要 <= M）
    s_lower = max(MIN_SETTING, d - base_min - s0)
    s_upper = m - base_max - s0

    if s_lower > s_upper:
        return {
            "status": "PAUSE",
            "reason": (
                "不存在不小于 101 的整数设定，能在试片允许的全部偏差下"
                "同时磨净划痕并保住成品厚度下限，应暂停返磨"
            ),
            "current_removal_range": [r0_min, r0_max],
            "scratch_depth": d,
            "removal_cap": m,
            "next_head": head,
            "candidate_setting_lower": s_lower,
            "candidate_setting_upper": s_upper,
        }

    return {
        "status": "NEXT_CUT",
        "setting_range": [s_lower, s_upper],
        "current_removal_range": [r0_min, r0_max],
        "after_cut_removal_range_at_lower": [s0 + s_lower + base_min, s0 + s_lower + base_max],
        "after_cut_removal_range_at_upper": [s0 + s_upper + base_min, s0 + s_upper + base_max],
        "scratch_depth": d,
        "removal_cap": m,
        "next_head": head,
    }


# ---------------------------------------------------------------- 封盒选片

def remaining_thickness_range(
    piece: dict, feasible: list[tuple[int, int]]
) -> tuple[int, int]:
    """按每组可行偏差分别算剩余厚度 H - R0，返回 (最薄, 最厚)。"""
    r0_min, r0_max = _extrema(
        feasible, piece["cuts_a_done"], piece["cuts_b_done"], piece["setting_total_used"]
    )
    return piece["initial_thickness"] - r0_max, piece["initial_thickness"] - r0_min


def _max_thickness_gap(
    a: dict, b: dict, feasible: list[tuple[int, int]]
) -> int:
    """在所有可行偏差上，a 比 b 厚最多能多出多少（整数 μm）。"""
    const = (
        a["initial_thickness"] - a["setting_total_used"]
        - b["initial_thickness"] + b["setting_total_used"]
    )
    cA = a["cuts_a_done"] - b["cuts_a_done"]
    cB = a["cuts_b_done"] - b["cuts_b_done"]
    # a-b = const - cA*bA - cB*bB，取其在可行偏差上的最大值
    _, hi = _extrema(feasible, -cA, -cB, const)
    return hi


def box_spread(pieces: list[dict], feasible: list[tuple[int, int]]) -> int:
    """整盒在全部可行偏差上的最大厚差（最厚片 - 最薄片，取最大）。"""
    gap = [
        _max_thickness_gap(a, b, feasible)
        for a in pieces
        for b in pieces
    ]
    return max(gap) if gap else 0


def box_fits(
    pieces: list[dict], feasible: list[tuple[int, int]], max_thickness_delta: int
) -> bool:
    """每组可行偏差下盒内最厚-最薄差都不超过上限。"""
    return box_spread(pieces, feasible) <= max_thickness_delta


def heftiest_box_set(
    candidates: list[dict],
    feasible: list[tuple[int, int]],
    max_thickness_delta: int,
    min_pieces: int = 2,
) -> list[dict] | None:
    """从候选片里选一盒：每组可行偏差下，盒内最厚与最薄之差都不超过上限。

    候选人须已由调用方筛为「原单可验收且未装盒」。返回片数最多的一组
    （同片数取候选输入中靠前的一组）；凑不成至少 min_pieces 片则返回 None。

    每组偏差下盒内极差 = max_{i,j}(T_i - T_j)，故整盒在所有偏差上的最大
    极差 = max_{i,j} max_{偏差}(T_i - T_j)，可先算好两两方向的最大厚度差
    再查子集，无需逐组偏差枚举子集。
    """
    from itertools import combinations

    n = len(candidates)
    if not feasible or n < min_pieces:
        return None

    # gap[i][j] = 在所有可行偏差下 T_j - T_i 的最大值（j 比 i 最多厚多少）。
    # 盒内两两差值都 ≤ 上限 <=> 每组偏差下最厚-最薄差 ≤ 上限。
    gap = [[_max_thickness_gap(candidates[j], candidates[i], feasible) for j in range(n)]
           for i in range(n)]

    for size in range(n, min_pieces - 1, -1):
        for idxs in combinations(range(n), size):  # 按候选顺序字典序，靠前者优先
            spread = max(gap[i][j] for i in idxs for j in idxs)
            if spread <= max_thickness_delta:
                return [candidates[i] for i in idxs]
    return None
