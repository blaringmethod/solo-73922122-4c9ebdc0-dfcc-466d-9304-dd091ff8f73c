#!/usr/bin/env bash
# /docs 同源演示：试片更正前后下一刀设定范围的变化。
# 用法：先 docker compose up 或 uvicorn app.main:app，再 bash scripts/demo.sh
set -euo pipefail
BASE=${BASE:-http://127.0.0.1:8000}
j() { python3 -m json.tool; }

echo "== 登记试片 1：10A+5B，设定总量 1515，实测总去料 [1590,1640] =="
curl -sS -X POST "$BASE/coupons" -H 'Content-Type: application/json' \
  -d '{"cuts_a":10,"cuts_b":5,"setting_total":1515,"measured_lo":1590,"measured_hi":1640}' | j

echo "== 登记试片 2（更正前宽区间）：4A+11B，实测 [1555,1595] =="
curl -sS -X POST "$BASE/coupons" -H 'Content-Type: application/json' \
  -d '{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1555,"measured_hi":1595}' | j

echo "== 校准：26 个偏差对同时成立 =="
curl -sS "$BASE/calibration" | j

PIECE='{"piece_no":1,"initial_thickness":2000,"scratch_depth":1700,"min_final_thickness":150,
        "cuts_a_done":10,"cuts_b_done":5,"setting_total_used":1515,"next_head":"B"}'

echo "== 更正前核算：下一刀 B 头设定范围 [107,207] =="
curl -sS -X POST "$BASE/orders" -H 'Content-Type: application/json' \
  -d "{\"pieces\":[$PIECE]}" | j

echo "== 矛盾试片登记被 409 退回（原记录保留） =="
curl -sS -w '\nHTTP %{http_code}\n' -X POST "$BASE/coupons" -H 'Content-Type: application/json' \
  -d '{"cuts_a":10,"cuts_b":5,"setting_total":1515,"measured_lo":1715,"measured_hi":1715}'

echo "== 更正试片 2：实测区间收窄为 [1575,1585] =="
curl -sS -X PUT "$BASE/coupons/2" -H 'Content-Type: application/json' \
  -d '{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1575,"measured_hi":1585}' | j

echo "== 校准收窄：6 个偏差对 =="
curl -sS "$BASE/calibration" | j

echo "== 更正后核算：设定范围放宽为 [101,213] =="
curl -sS -X POST "$BASE/orders" -H 'Content-Type: application/json' \
  -d "{\"pieces\":[$PIECE]}" | j
