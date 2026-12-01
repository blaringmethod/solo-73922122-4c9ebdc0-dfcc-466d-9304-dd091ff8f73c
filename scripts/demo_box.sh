#!/usr/bin/env bash
# /docs 同源演示：备片封盒（按每组可行偏差的厚差选片、不占片、同片只入一盒、
# 结果按原单快照、同一单再封）。
# 用法：先 docker compose up 或 uvicorn app.main:app，再 bash scripts/demo_box.sh
set -euo pipefail
BASE=${BASE:-http://127.0.0.1:8000}
j() { python3 -m json.tool; }
post() { curl -sS -X POST "$BASE$1" -H 'Content-Type: application/json' -d "$2"; }
show_box() { post /boxes "$1" | j; }

PIECE1='{"piece_no":1,"initial_thickness":2000,"scratch_depth":1560,"min_final_thickness":360,"cuts_a_done":10,"cuts_b_done":5,"setting_total_used":1515,"next_head":"B"}'
PIECE2='{"piece_no":2,"initial_thickness":2000,"scratch_depth":1560,"min_final_thickness":360,"cuts_a_done":5,"cuts_b_done":10,"setting_total_used":1515,"next_head":"B"}'
PIECE3='{"piece_no":3,"initial_thickness":2000,"scratch_depth":1700,"min_final_thickness":150,"cuts_a_done":10,"cuts_b_done":5,"setting_total_used":1515,"next_head":"B"}'

echo "== 登记两张试片（宽校准 26 个偏差对） =="
post /coupons '{"cuts_a":10,"cuts_b":5,"setting_total":1515,"measured_lo":1590,"measured_hi":1640}' | j
post /coupons '{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1555,"measured_hi":1595}' | j

echo "== 建单：1/2 可验收（走刀不同），3 下一刀 =="
ORDER=$(post /orders "{\"pieces\":[$PIECE1,$PIECE2,$PIECE3]}")
echo "$ORDER" | j
OID=$(echo "$ORDER" | python3 -c 'import json,sys; print(json.load(sys.stdin)["order_id"])')

echo "== 宽校准封盒：每组偏差下 1/2 的剩余厚度差最大 70 > 上限 60 → 空结果，不占片 =="
show_box "{\"order_id\":$OID,\"piece_nos\":[1,2,3],\"max_thickness_delta\":60}"

echo "== 收窄试片 2（可行偏差缩到 6 对），重新建单 =="
curl -sS -X PUT "$BASE/coupons/2" -H 'Content-Type: application/json' \
  -d '{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1575,"measured_hi":1585}' | j
ORDER2=$(post /orders "{\"pieces\":[$PIECE1,$PIECE2,$PIECE3]}")
OID2=$(echo "$ORDER2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["order_id"])')

echo "== 窄校准封盒：最大厚差 45 ≤ 60 → 整盒入账（返回盒号与片号） =="
show_box "{\"order_id\":$OID2,\"piece_nos\":[1,2,3],\"max_thickness_delta\":60}"

echo "== 同单再封：1/2 已入盒、3 非可验收 → 空结果，不重复占片 =="
show_box "{\"order_id\":$OID2,\"piece_nos\":[1,2,3],\"max_thickness_delta\":60}"

echo "== 旧单（宽校准快照）依旧不成盒：结果不随试片更正变化 =="
show_box "{\"order_id\":$OID,\"piece_nos\":[1,2,3],\"max_thickness_delta\":60}"

echo "== 按盒号取回 =="
curl -sS "$BASE/boxes/1" | j
