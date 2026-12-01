"""真实 uvicorn 进程的 HTTP 并发压测（独立核对厚差）。

前置：另起服务（例如 `uvicorn app.main:app --port 8011`，空库），
运行：`.venv/bin/python -I /tmp/...` 由调用方决定；本文件按 BASE 环境变量取址。

覆盖：
1. 同一单 8 个并发封盒请求：不重复占片、入选片在每组可行偏差下厚差 ≤ 上限；
2. 两个单同时封盒：互不阻塞、都成功；
3. 窄校准两片：返回的 box_spread 与逐偏差对穷举一致，上限少 1 μm 即空结果。
"""

import json
import os
import threading
import urllib.error
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:8011")


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.load(r)


C1 = dict(cuts_a=10, cuts_b=5, setting_total=1515, measured_lo=1590, measured_hi=1640)
C2_TIGHT = dict(cuts_a=4, cuts_b=11, setting_total=1515, measured_lo=1575, measured_hi=1585)


def piece(no, nA=10, nB=5, d=1560, l=360, h=2000):
    return dict(
        piece_no=no,
        initial_thickness=h,
        scratch_depth=d,
        min_final_thickness=l,
        cuts_a_done=nA,
        cuts_b_done=nB,
        setting_total_used=1515,
        next_head="B",
    )


def independent_spread(order_id, box_id):
    """按原单快照的每组偏差独立算盒内最厚-最薄差。"""
    order = get(f"/orders/{order_id}")
    box = get(f"/boxes/{box_id}")
    pieces = {p["piece_no"]: p for p in order["pieces"]}
    worst = 0
    for bA, bB in order["feasible_pairs"]:
        rems = []
        for no in box["piece_nos"]:
            p = pieces[no]
            r0 = p["setting_total_used"] + p["cuts_a_done"] * bA + p["cuts_b_done"] * bB
            rems.append(p["initial_thickness"] - r0)
        worst = max(worst, max(rems) - min(rems))
    return worst, len(order["feasible_pairs"])


def main():
    assert post("/coupons", C1)[0] == 201
    assert post("/coupons", C2_TIGHT)[0] == 201

    # 1) 同一单 8 并发：奇片 10A/5B、偶片 5A/10B；上限 0 只允许同组厚差为 0
    pieces = [piece(i, nA=10 if i % 2 else 5, nB=5 if i % 2 else 10) for i in range(1, 9)]
    status, order = post("/orders", {"pieces": pieces})
    assert status == 201 and order["status"] == "ACCEPTABLE"
    oid = order["order_id"]
    results = []
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        results.append(
            post(
                "/boxes",
                {"order_id": oid, "piece_nos": list(range(1, 9)), "max_thickness_delta": 0},
            )
        )

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    boxed = [(s, b) for s, b in results if b["box_id"] is not None]
    empty = [(s, b) for s, b in results if b["box_id"] is None]
    all_nos = [no for _, b in results for no in b["piece_nos"]]
    print("1) 同单 8 并发：", len(boxed), "盒成功，", len(empty), "空结果；片号", all_nos)
    assert len(boxed) == 2 and len(empty) == 6, (len(boxed), len(empty))
    assert sorted(len(b["piece_nos"]) for _, b in boxed) == [4, 4]
    assert len(all_nos) == len(set(all_nos)) == 8
    for s, b in boxed:
        worst, pairs = independent_spread(oid, b["box_id"])
        print(f"   盒 {b['box_id']} 片 {b['piece_nos']} 独立穷举厚差 {worst}（{pairs} 组偏差）")
        assert worst == 0
        assert s == 201

    # 2) 不同单并发
    order_a = post("/orders", {"pieces": [piece(1), piece(2), piece(3)]})[1]
    order_b = post("/orders", {"pieces": [piece(1), piece(2), piece(3)]})[1]
    out = {}
    barrier2 = threading.Barrier(2)

    def w2(key, oid_):
        barrier2.wait()
        out[key] = post(
            "/boxes", {"order_id": oid_, "piece_nos": [1, 2, 3], "max_thickness_delta": 60}
        )

    t1 = threading.Thread(target=w2, args=("a", order_a["order_id"]))
    t2 = threading.Thread(target=w2, args=("b", order_b["order_id"]))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    print("2) 不同单并发：", {k: (v[0], v[1]["piece_nos"]) for k, v in out.items()})
    assert out["a"][0] == 201 and out["b"][0] == 201
    assert out["a"][1]["piece_nos"] == [1, 2, 3]
    assert out["b"][1]["piece_nos"] == [1, 2, 3]

    # 3) 窄校准两片：1 号 10A/5B、2 号 5A/10B，厚差 45
    order_c = post("/orders", {"pieces": [piece(1), piece(2, nA=5, nB=10)]})[1]
    status, box_c = post(
        "/boxes", {"order_id": order_c["order_id"], "piece_nos": [1, 2], "max_thickness_delta": 45}
    )
    assert status == 201, box_c
    worst, pairs = independent_spread(order_c["order_id"], box_c["box_id"])
    print(f"3) 窄校准两片：box_spread={box_c['box_spread']}，独立穷举 {worst}（{pairs} 组偏差）")
    assert worst == 45 and box_c["box_spread"] == 45
    status2, box_c2 = post(
        "/boxes", {"order_id": order_c["order_id"], "piece_nos": [1, 2], "max_thickness_delta": 44}
    )
    print("   上限 44：", status2, box_c2["box_id"], box_c2["reason"])
    assert status2 == 200 and box_c2["box_id"] is None
    print("全部 HTTP 并发/厚差核对通过")


if __name__ == "__main__":
    main()
