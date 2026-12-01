"""FastAPI 入口：试片登记/更正、返磨核算与备片封盒。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import RedirectResponse

from . import boxing
from . import database as db
from .domain import (
    BIAS_MAX,
    BIAS_MIN,
    evaluate_piece,
    feasible_biases,
)
from .schemas import BoxIn, CouponIn, OrderIn


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="相机滤镜返磨核算与备片封盒 API",
    description=(
        "两只磨头 A/B 固定偏差 ∈ [-100,100]，每刀设定 ≥ 101 μm，"
        "实际去料 = 设定 + 磨头偏差。试片登记实测总去料闭区间做联合校准；"
        "核算单在所有可行偏差下判定可验收、给出下一刀整数设定范围，或提示暂停。"
        "备片封盒从同一张已存核算单的可验收片里按每组可行偏差核算剩余厚度，"
        "挑出片数最多、盒内厚差又不超上限的一组整盒入账。"
    ),
    version="1.1.0",
    lifespan=lifespan,
)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse(url="/docs")


# ---------------------------------------------------------------- 试片管理

@app.post("/coupons", status_code=201, tags=["试片"])
def add_coupon(payload: CouponIn):
    """登记一张试片。

    若新增后现行试片无法同时成立（不存在任何偏差对满足全部闭区间），
    退回并保留原记录。
    """
    existing = db.list_coupons()
    proposed = existing + [payload.model_dump()]
    if not feasible_biases(proposed):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "REJECTED_INFEASIBLE",
                "message": "新增试片后无任何偏差对可同时满足全部现行试片，已退回并保留原记录",
                "rejected": payload.model_dump(),
            },
        )
    return db.insert_coupon(payload.model_dump())


@app.put("/coupons/{coupon_id}", tags=["试片"])
def correct_coupon(coupon_id: int, payload: CouponIn):
    """更正试片读数。更正后若现行试片无法同时成立，退回并保留原记录。"""
    existing = db.list_coupons()
    if not any(c["id"] == coupon_id for c in existing):
        raise HTTPException(status_code=404, detail=f"试片 {coupon_id} 不存在")
    proposed = [
        payload.model_dump() if c["id"] == coupon_id else _public_coupon(c) for c in existing
    ]
    if not feasible_biases(proposed):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "REJECTED_INFEASIBLE",
                "message": "更正后无任何偏差对可同时满足全部现行试片，已退回并保留原记录",
                "rejected": payload.model_dump(),
            },
        )
    return db.update_coupon(coupon_id, payload.model_dump())


@app.get("/coupons", tags=["试片"])
def get_coupons():
    return db.list_coupons()


@app.delete("/coupons/{coupon_id}", tags=["试片"])
def remove_coupon(coupon_id: int):
    if not db.delete_coupon(coupon_id):
        raise HTTPException(status_code=404, detail=f"试片 {coupon_id} 不存在")
    return {"deleted": coupon_id}


@app.get("/calibration", tags=["试片"])
def calibration():
    """查看当前校准结果：可行偏差对及其包围盒。"""
    coupons = db.list_coupons()
    pairs = feasible_biases(coupons)
    if not pairs:
        return {
            "coupon_count": len(coupons),
            "feasible": False,
            "feasible_count": 0,
            "bias_domain": {"bA": [BIAS_MIN, BIAS_MAX], "bB": [BIAS_MIN, BIAS_MAX]},
        }
    bas = [p[0] for p in pairs]
    bbs = [p[1] for p in pairs]
    return {
        "coupon_count": len(coupons),
        "feasible": True,
        "feasible_count": len(pairs),
        "bA_range": [min(bas), max(bas)],
        "bB_range": [min(bbs), max(bbs)],
        "bias_domain": {"bA": [BIAS_MIN, BIAS_MAX], "bB": [BIAS_MIN, BIAS_MAX]},
    }


# ---------------------------------------------------------------- 核算单

@app.post("/orders", tags=["核算"], status_code=201)
def create_order(payload: OrderIn):
    """一单核算多片，共用一次校准结果。

    核算瞬间读取已入账试片并快照；同单所有片使用同一份读数与可行偏差集合，
    核算期间对试片的后续更正不影响本单结果。
    """
    coupons = db.list_coupons()
    snapshot = [_public_coupon(c) for c in coupons]
    feasible = feasible_biases(snapshot)
    if not feasible:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "NO_FEASIBLE_BIAS",
                "message": "现行试片不存在共同成立的偏差对，无法核算；请先更正试片",
            },
        )

    pieces_out: list[dict] = []
    statuses = set()
    for p in payload.pieces:
        result = evaluate_piece(p.model_dump(), feasible)
        statuses.add(result["status"])
        pieces_out.append(
            {
                "piece_no": p.piece_no,
                **p.model_dump(),
                "result": result,
            }
        )

    if statuses == {"ACCEPTABLE"}:
        order_status = "ACCEPTABLE"
    elif "PAUSE" in statuses:
        order_status = "PAUSE"
    else:
        order_status = "NEXT_CUT"

    order_id = db.save_order(snapshot, feasible, pieces_out, order_status)
    return {
        "order_id": order_id,
        "status": order_status,
        "coupon_snapshot": snapshot,
        "feasible_count": len(feasible),
        "pieces": pieces_out,
    }


@app.get("/orders/{order_id}", tags=["核算"])
def get_order(order_id: int):
    order = db.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"核算单 {order_id} 不存在")
    return order


# ---------------------------------------------------------------- 备片封盒

@app.post("/boxes", tags=["封盒"], response_model=None)
def create_box(payload: BoxIn, response: Response):
    """为一单已存核算单封一盒。

    只取原单判为可验收、尚未装盒的候选片；按原单快照的每组可行偏差分别算
    剩余厚度，每组偏差下盒内最厚-最薄差都须 ≤ 上限。落库时以仍可用的片为准
    重选片数最多的一组（至少两片），整盒入账返回盒号与片号（201）；凑不成盒
    返回 200 与空结果（`box_id` 为 null），不占片。同一单的同一片只能入盒一次。
    同一单并发封盒按先到先得排队，后续请求按剩余可用片重选。
    """
    try:
        result = boxing.create_box(
            payload.order_id, payload.piece_nos, payload.max_thickness_delta
        )
    except LookupError:
        raise HTTPException(
            status_code=404, detail=f"核算单 {payload.order_id} 不存在"
        )
    response.status_code = 201 if result["box_id"] is not None else 200
    return result


@app.get("/boxes/{box_id}", tags=["封盒"])
def get_box(box_id: int):
    box = db.get_box(box_id)
    if box is None:
        raise HTTPException(status_code=404, detail=f"盒 {box_id} 不存在")
    return box


def _public_coupon(row: dict) -> dict:
    return {
        "cuts_a": row["cuts_a"],
        "cuts_b": row["cuts_b"],
        "setting_total": row["setting_total"],
        "measured_lo": row["measured_lo"],
        "measured_hi": row["measured_hi"],
    }
