# 相机滤镜返磨核算服务

FastAPI + SQLite。去料量、厚度全部用**整数微米（μm）**。两只磨头 A、B 各有
固定整数偏差 `bA, bB ∈ [-100, 100]`；每刀设定 `s ≥ 101`，该刀**实际去料
= 设定值 + 所选磨头偏差**。

## 业务模型

### 试片（同批校准）

每张试片登记：A/B 两头刀数 `kA, kB`、各刀设定之和 `S`、实测总去料闭区间
`[lo, hi]`。偏差对 `(bA, bB)` 让该试片成立当且仅当

```
lo ≤ S + kA·bA + kB·bB ≤ hi
```

校准结果 = 让**全部现行试片同时成立**的全部整数偏差对（在 201×201 偏差域内穷举，
至多 40401 个）。

- 新增 / 更正试片后若可行偏差对为空 → `409 REJECTED_INFEASIBLE`，事务退回，
  原记录保留。
- 无试片时整个偏差域都可行（40401 对）。

### 核算片

每片输入：初厚 `H`、划痕深度 `D`、成品厚度下限 `L`、A/B 已走刀数 `nA, nB`、
已走刀设定总量 `S0`、下一刀磨头 `head`。

当前总去料 `R0 = S0 + nA·bA + nB·bB`，剩余厚度 `H − R0`。

- 磨净条件：`R0 ≥ D`
- 保厚条件：`H − R0 ≥ L`，等价 `R0 ≤ M`，其中 `M = H − L`

**可验收**：在试片允许的**每一组**偏差下都已同时磨净且保厚
（即 `min R0 ≥ D` 且 `max R0 ≤ M`）。

否则核算下一刀。下一刀后总去料
`R1 = S0 + s + (nA+[head=A])·bA + (nB+[head=B])·bB`，要求对所有可行偏差对
`D ≤ R1 ≤ M`，得到整数设定闭区间：

```
s_lower = max(101, D − S0 − min(cA·bA + cB·bB))
s_upper =       M − S0 − max(cA·bA + cB·bB)
```

- `s_lower ≤ s_upper`：返回 `NEXT_CUT` 与 `[s_lower, s_upper]`，区间内任一
  整数设定都能在所有可行偏差下磨净且保厚。
- `s_lower > s_upper`：返回 `PAUSE`，提示暂停返磨（含各自的边界值，便于排查）。

### 一单多片与读数快照

- 一单可含多片，**共用同一次校准结果**；整单状态按片结果汇总
  （全 ACCEPTABLE → ACCEPTABLE；含 PAUSE → PAUSE；否则 NEXT_CUT）。
- 建单瞬间把当时已入账试片、可行偏差对快照写入 `orders` 表。核算期间仍可
  更正试片，但**同单结果永远基于同一份已入账读数**；`GET /orders/{id}`
  取回的就是建单时的快照。

### 备片封盒

装配员从一盒返磨滤镜里任取两片（最多 12 个候选片号）装进双通道相机。

- 输入：**已存核算单号**（`order_id`）、候选片号（最多 12 个）、厚差上限
  `max_thickness_delta`（整数 μm，≥ 0）。
- 候选只取该单**原单判为 `ACCEPTABLE` 且尚未装盒**的片；`NEXT_CUT`/`PAUSE`
  片不参与（空结果里会列出 `not_acceptable_piece_nos`）。
- 逐组偏差核算：用该单**落库时保存的可行偏差对**，对每组 `(bA,bB)` 分别算
  盒内各片剩余厚度 `H − (S0 + nA·bA + nB·bB)`；**每一组偏差下**盒内最厚与
  最薄的差都须 `≤ 上限`，等价于两两最大厚差在所有偏差上的最大值 ≤ 上限。
- 在上述片里选**片数最多**的一组（同片数取候选里靠前的一组）；每盒**至少
  两片**。凑不成返回空结果（`box_id: null`，HTTP 200），不占任何片。
- 整盒入账返回盒号与片号（HTTP 201）。`box_pieces` 对
  `(order_id, piece_no)` 建唯一约束：**同一单的同一片只能入盒一次**。
- 落库时在 `BEGIN IMMEDIATE` 事务内复核片号仍未占用、按当时仍可用的片重选；
  写入失败/竞态整体回滚，不占片。
- 并发按单隔离：同一单的请求按先到先得串行并重选，**一张单在核对厚差时，
  其他单的封盒照常办完**。

## 启动

### Docker Compose（要求方式）

```bash
docker compose up --build
# 浏览器打开 http://localhost:8000/docs （/ 自动跳转 /docs）
```

SQLite 数据文件挂载在宿主机 `./data/reground.db`。

### 本地直接运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload
```

## 在 /docs 演示「更正前后设定范围」

服务起来后打开 `http://localhost:8000/docs`，按下列顺序试（也可直接
`bash scripts/demo.sh`）：

1. `POST /coupons` 登记试片 1
   `{"cuts_a":10,"cuts_b":5,"setting_total":1515,"measured_lo":1590,"measured_hi":1640}`
2. `POST /coupons` 登记试片 2（宽区间）
   `{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1555,"measured_hi":1595}`
3. `GET /calibration` 看到 `feasible_count = 26`
4. `POST /orders` 核算演示片
   ```json
   {"pieces":[{"piece_no":1,"initial_thickness":2000,"scratch_depth":1700,
     "min_final_thickness":150,"cuts_a_done":10,"cuts_b_done":5,
     "setting_total_used":1515,"next_head":"B"}]}
   ```
   结果 `NEXT_CUT`，**设定范围 [107, 207]**。
5. 再 `POST /coupons` 一张矛盾试片
   `{"cuts_a":10,"cuts_b":5,"setting_total":1515,"measured_lo":1715,"measured_hi":1715}`
   → `409`，提示退回且原记录保留。
6. `PUT /coupons/2` 更正试片 2（区间收窄）
   `{"cuts_a":4,"cuts_b":11,"setting_total":1515,"measured_lo":1575,"measured_hi":1585}`
7. `GET /calibration` 看到 `feasible_count` 从 26 缩到 **6**。
8. 重新 `POST /orders` 核算同一片 → **设定范围放宽为 [101, 213]**
   （校准越确定，最坏情况余量越小，可用设定区间越宽）。
9. `GET /orders/1` 验证旧单快照仍是更正前的 26 个偏差对与 `[107,207]`。

补充演示：把片的 `min_final_thickness` 改成 500（总去料上限 1500 < 划痕
1700）→ `PAUSE`；一单放三片可同时看到 `NEXT_CUT / ACCEPTABLE / PAUSE`。

## 在 /docs 演示「备片封盒」

也可直接 `bash scripts/demo_box.sh`：

1. 登记试片 1、2（与上面的宽区间版本相同），`POST /orders` 下三片：
   `1`、`2` 可验收但已走刀不同（10A/5B 与 5A/10B），`3` 为下一刀。
2. `POST /boxes`
   `{"order_id":<单号>,"piece_nos":[1,2,3],"max_thickness_delta":60}`
   宽校准（26 个偏差对）下 1/2 的剩余厚度差值达 70 μm，超过 60，3 号又
   非可验收 → **空结果**（200，`box_id: null`），片未入盒。
3. `PUT /coupons/2` 把试片 2 收窄为 `[1575,1585]`（可行偏差缩到 6 对），
   重新 `POST /orders` 同样三片。
4. 再 `POST /boxes` 上限 60 → **整盒入账**（201）：盒号 + 片号
   `[1,2]`，`box_spread = 45`（≤ 60）。
5. 同单再封 → 1/2 已入盒、3 非可验收，剩不下两片 → 空结果，不重复占片。
6. 用旧单号再封 → 仍按宽校准快照判定，不成盒，证明结果不随试片更正变化。

## API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/coupons` | 登记试片；使全体不可同时成立则 409 退回 |
| PUT | `/coupons/{id}` | 更正试片；同上退回并保留原记录 |
| GET | `/coupons` | 列出现行试片 |
| DELETE | `/coupons/{id}` | 删除试片 |
| GET | `/calibration` | 当前可行偏差对数量与包围盒 |
| POST | `/orders` | 一单核算多片，返回验收/设定范围/暂停 |
| GET | `/orders/{id}` | 取单（含建单时试片快照与结果） |
| POST | `/boxes` | 按已存核算单封盒：成功 201，凑不成 200 + 空结果 |
| GET | `/boxes/{id}` | 取盒（盒号、单号、厚差上限、片号） |

入参校验（Pydantic）：刀数非负且至少一头有刀；设定总量 ≥ 101×刀数；
实测区间下界 ≤ 上界；划痕深度、成品下限不超过初厚；单内片号唯一；
封盒候选片号 1~12 个且不重复、厚差上限 ≥ 0。

## 目录

```
app/domain.py    纯计算：偏差穷举、试片成立性、单片核算、封盒选片（无 IO）
app/database.py  SQLite：coupons / orders / order_pieces / boxes / box_pieces
app/boxing.py    封盒编排：原单快照选片、落库复核、按单锁
app/schemas.py   请求模型与整数校验
app/main.py      路由与快照逻辑
tests/           36 个 pytest 用例（含独立穷举对拍）
scripts/demo.sh  /docs 同源 curl 演示（核算）
scripts/demo_box.sh  /docs 同源 curl 演示（封盒）
scripts/http_concurrency_check.py  真实 HTTP 并发封盒压测
```

## 自测结果

```
$ .venv/bin/python -m pytest -q
36 passed, 1 warning in 9.11s

$ BASE=http://127.0.0.1:8012 .venv/bin/python -I scripts/http_concurrency_check.py
1) 同单 8 并发： 2 盒成功， 6 空结果；片号 [1, 3, 5, 7, 2, 4, 6, 8]
   盒 2 片 [1, 3, 5, 7] 独立穷举厚差 0（6 组偏差）
   盒 3 片 [2, 4, 6, 8] 独立穷举厚差 0（6 组偏差）
2) 不同单并发： {'b': (201, [1, 2, 3]), 'a': (201, [1, 2, 3])}
3) 窄校准两片：box_spread=45，独立穷举 45（6 组偏差）
   上限 44： 200 None NO_FEASIBLE_BOX
全部 HTTP 并发/厚差核对通过
```

覆盖：

- 偏差域穷举、单/双试片可行集（1105、26、6 个偏差对）、矛盾组合为空集；
- 设定区间与**独立暴力穷举**对拍（A/B 两头、宽/窄两种校准）；
- 可验收判定、PAUSE（上限不足、被 101 下限逼停两种）；
- API：登记 409 退回且原记录保留、更正回滚、更正前后范围 [107,207]→[101,213]、
  一单三片共用校准、旧单快照不随后续更正变化、无试片用全偏差域、422 入参校验、
  /docs 重定向。
- 封盒领域层：剩余厚度区间与逐偏差对穷举一致；盒内厚差与逐偏差对穷举一致
  （含方向性差值）；选片为片数最多且逐组偏差都达标；同片数按候选顺序取；
  少于两片返回空。
- 封盒 API：只取可验收且未入盒的片；厚差超限/片数不足/未知片号/重复片号；
  成功 201、凑不成 200 + 空结果；失败不占片；同一单同一片只能入一盒（DB 唯一
  约束 + 落库复核）；原单快照决定厚差；整单 PAUSE 仍可封其中可验收片。
- 并发：同一单 8 并发 → 不重复占片；两单并发各自成功；一单核对厚差时另一单
  照常办完（注入慢核对钩子验证）。
- 另用真实 uvicorn 进程跑通 `scripts/demo.sh`、`scripts/demo_box.sh` 与
  `scripts/http_concurrency_check.py`，`/docs` 返回 200。

## 余项 / 未做

- 本机环境无 Docker daemon（无 `docker` 命令），Dockerfile / compose 已写好
  但未在本机实际构建；用本地 `uvicorn` 完整验证（镜像基于 `python:3.11-slim`，
  命令与本地一致）。首次在 Docker 启动时请执行
  `docker compose up --build` 并打开 `http://localhost:8000/docs` 按上面的
  封盒演示操作一次。
- 选片按「片数最多、同片数取候选靠前」做子集枚举（最多 12 个候选，最坏
  2^12 子集 × 两两差值），当前宽校准 12 片约 1.8 s（4 万偏差对）；若放宽
  候选规模需换成区间排序/DP。
- 未做鉴权、分页与多批次隔离（表中预留 `batch_id`，当前接口固定 `default` 批）。
- 封盒与核算的台账目前无撤销接口（已入盒片不可再封，但也不支持作废重开）。

