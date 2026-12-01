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

入参校验（Pydantic）：刀数非负且至少一头有刀；设定总量 ≥ 101×刀数；
实测区间下界 ≤ 上界；划痕深度、成品下限不超过初厚；单内片号唯一。

## 目录

```
app/domain.py    纯计算：偏差穷举、试片成立性、单片核算（无 IO，可独立测试）
app/database.py  SQLite：coupons / orders / order_pieces，写入串行锁
app/schemas.py   请求模型与整数校验
app/main.py      路由与快照逻辑
tests/           18 个 pytest 用例（含独立穷举对拍）
scripts/demo.sh  /docs 同源 curl 演示
```

## 自测结果

```
$ .venv/bin/python -m pytest -q
18 passed, 1 warning in 3.84s
```

覆盖：

- 偏差域穷举、单/双试片可行集（1105、26、6 个偏差对）、矛盾组合为空集；
- 设定区间与**独立暴力穷举**对拍（A/B 两头、宽/窄两种校准）；
- 可验收判定、PAUSE（上限不足、被 101 下限逼停两种）；
- API：登记 409 退回且原记录保留、更正回滚、更正前后范围 [107,207]→[101,213]、
  一单三片共用校准、旧单快照不随后续更正变化、无试片用全偏差域、422 入参校验、
  /docs 重定向。
- 另用真实 uvicorn 进程跑通 scripts/demo.sh 全部步骤，`/docs` 返回 200。

## 余项 / 未做

- 本机环境无 Docker daemon，Dockerfile / compose 已写好但未在本机实际构建
  （镜像基于 `python:3.11-slim`，命令与本地验证一致）。
- 未做鉴权、分页与多批次隔离（表中预留 `batch_id`，当前接口固定 `default` 批）。
- 偏差穷举为 4 万级整数运算，单次校准毫秒级；若后续偏差域扩大需改线性规划/
  增量维护。
