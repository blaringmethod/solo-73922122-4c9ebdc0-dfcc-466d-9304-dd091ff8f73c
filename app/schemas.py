"""Pydantic 请求/响应模型（v2）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

Head = Literal["A", "B"]


class CouponIn(BaseModel):
    cuts_a: int = Field(ge=0, description="A 磨头刀数（非负整数）")
    cuts_b: int = Field(ge=0, description="B 磨头刀数（非负整数）")
    setting_total: int = Field(
        ge=0, description="设定总量；若有刀，每刀设定均不小于 101，故总量 >= 101*刀数"
    )
    measured_lo: int = Field(description="实测总去料闭区间下界（整数 μm）")
    measured_hi: int = Field(description="实测总去料闭区间上界（整数 μm）")

    @model_validator(mode="after")
    def _check(self):
        if self.measured_lo > self.measured_hi:
            raise ValueError("measured_lo 不能大于 measured_hi")
        total_cuts = self.cuts_a + self.cuts_b
        if total_cuts == 0:
            raise ValueError("两头刀数不能同时为 0")
        if self.setting_total < 101 * total_cuts:
            raise ValueError("每刀设定至少 101，设定总量必须 >= 101 × 总刀数")
        return self


class CouponOut(CouponIn):
    id: int
    batch_id: str


class PieceIn(BaseModel):
    piece_no: int = Field(ge=1, description="片号（单内唯一，从 1 开始）")
    initial_thickness: int = Field(ge=0, description="初厚（整数 μm）")
    scratch_depth: int = Field(ge=0, description="划痕深度（整数 μm）")
    min_final_thickness: int = Field(ge=0, description="成品厚度下限（整数 μm）")
    cuts_a_done: int = Field(ge=0, description="A 头已走刀数")
    cuts_b_done: int = Field(ge=0, description="B 头已走刀数")
    setting_total_used: int = Field(ge=0, description="已走刀设定总量")
    next_head: Head = Field(description="下一刀磨头")

    @model_validator(mode="after")
    def _check(self):
        total_cuts = self.cuts_a_done + self.cuts_b_done
        if total_cuts == 0:
            raise ValueError("已走刀数不能两头同时为 0（核算的是返磨下一刀）")
        if self.setting_total_used < 101 * total_cuts:
            raise ValueError("已走刀每刀设定至少 101，设定总量必须 >= 101 × 已走刀总数")
        if self.scratch_depth > self.initial_thickness:
            raise ValueError("划痕深度不能超过初厚")
        if self.min_final_thickness > self.initial_thickness:
            raise ValueError("成品厚度下限不能超过初厚")
        return self


class OrderIn(BaseModel):
    pieces: list[PieceIn] = Field(min_length=1, description="一单可核算多片")

    @model_validator(mode="after")
    def _check_unique(self):
        nos = [p.piece_no for p in self.pieces]
        if len(set(nos)) != len(nos):
            raise ValueError("单内 piece_no 不能重复")
        return self


class BoxIn(BaseModel):
    order_id: int = Field(ge=1, description="已存核算单号")
    piece_nos: list[int] = Field(
        min_length=1,
        max_length=12,
        description="候选片号（最多 12 个，须为该单内片号）",
    )
    max_thickness_delta: int = Field(
        ge=0, description="允许的盒内最厚-最薄差上限（整数 μm）"
    )

    @model_validator(mode="after")
    def _check_unique(self):
        if len(set(self.piece_nos)) != len(self.piece_nos):
            raise ValueError("候选片号不能重复")
        if any(no < 1 for no in self.piece_nos):
            raise ValueError("片号须为正整数")
        return self
