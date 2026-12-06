# V2 设计（修订版）：执行模型不重写，做“有门控的规范化”

Date: 2026-12-06. Owner: P15. Worktree `/home/abc/gsim-sv-proto-v2`, branch
`v2-design`, base master `3a1f501`。设计 + M1/M2 测量，产品默认 codegen 不变。

> **本版修订了两个关键点（见附录 B/C）**
> 1. 上一版写的 “87.8% 的静态 op 每拍执行” 是错的：那是 `A / cut_edges`
>    （21,549 / 24,553）的巧合。正确的是 `A / F` = **17.0% (full) /
>    15.3% (prefix)**。gating 跳过 83–85% 的静态 tree op，**ungated 会执行
>    5.9–6.6 倍的 tree op，否决**。
> 2. GSIM `SuperNodeMaxSize=35` 的单位和 238 ENodes/unit 的来源在附录 C。

---

## 结果（2026-12-06，M1/M2 实测，推翻 A.5 的乐观估计）

M1 实现并测完，**G1 失败（wall 门）**，按预先注册的决策树停止，M2 不再开写。

| 项 | 结果 |
|---|---|
| E3 语义 bug | 定位为 `_new_comb` 用 `len(nodes)` 分配 id，在 CSE/DCE 删点后与存活 id 冲突。已修；新增 `test_new_comb_avoids_id_collision` 与 `tests/v2_equiv.py`（17 fixtures flatten+interp 全过）。修复后 E3 真实效果只有 F −3.8%、M +8%、prefix +1.3%（噪声）。 |
| ext-fold | 删除 12,243 个 zext；F 126,536 → 114,293（−9.68%） |
| case switch（L≥8） | 171 条链、7,520 op → 171；F 合计 **126,536 → 108,757（−14.05%）** |
| 结构 | fields 5,201→4,861，groups 795→683，words 100→86，`.text` 1,071,733→1,011,021（−5.66%） |
| 正确性 | 200k `1d40202d...` 与 full `0a299bbf...` **bit-identical**；fixtures 14/14 PASS |
| 动态 A（200k） | 19,693.7 → 17,994.6（**−8.63%**） |
| wall（3 轮交错，core 12） | 200k：ext 0.986x / case 0.991x / both **0.980x**；full：ext 0.987x / case 0.993x / both **0.999x** |
| M2 上界探针（`--act-all`，全组无条件执行，仍保留 field 开销） | 200k 0.566 s → **2.423 s（4.28x 慢）**；ungated 即使省掉 field 开销也回不来 |

**结论**：A −8.6% 只换到 wall −0.1~−2%，wall 由每步固定成本/布局主导，不是 tree
op 数。V2-N 的“消除 op”路线不成立；ungated 更被 4.28x 的探针直接封死。产品保留
v1 默认，仅保留 E3 的 id 冲突修复（独立 bug fix，需单独评审）。A.5 的概率表作废，
保留作为“设计时的错误乐观”记录。

---

## A. 结论摘要

### A.1 目标（主代理已拍板）

| 指标 | 现状 | 承诺 | stretch |
|---|---:|---:|---:|
| plain clang `-O3 -flto` | 3.784 s | **≤3.3 s** | ≤3.0 s |
| PGO clang `-O3 -march=v3` | 2.870 s | **≤2.6 s** | ≤2.5 s |
| 正确性 | 四 golden | bit-identical | — |

需要的加速：plain 1.147x、PGO 1.104x。两者都是“真实减少每拍工作”的量级，
不是换编译器能解决的（P8 已经把编译器红利吃干）。

### A.2 执行覆盖率的正确口径（新增）

| 量 | 定义 | 值 |
|---|---|---:|
| F | EIR 全部 tree instance 数（`stats.F`，含 sink） | 126,536 |
| A (full) | 每拍实际求值的 tree op（`--profile`） | 21,549.8 |
| A (200k) | 同上，P7 §5b | 19,319.9 |
| **A/F (full)** | 静态 op 的每拍执行比例 | **17.03%** |
| **A/F (prefix)** | 同上 | **15.27%** |
| C | 跨组依赖边（`groups.g192.json: cut_edges`） | 24,553 |
| A/C | 巧合，无定义 | 87.8%（错） |

结论：**活动位省掉 83–85% 的静态 op**，是模型成立的核心；任何“去门控”方案
都要先解释如何不付这 5–6 倍的 tree op。V2-D（ungated）因此从候选里删除。

### A.3 三个原始候选 + 一个替代方案

| 候选 | 结论 | 依据 |
|---|---|---|
| **V2-A** 谓词共享 + 融合树 | **否决** | 等价 P7 b4f4：A −14.3%，prefix +0.11% |
| **V2-B** 20–50 小组 + 每组函数 | **否决** | P9 g48/64/96 = 0.688/0.864/0.925；GSIM 单位是 node 不是 op |
| **V2-C** LUT + lazy mux | LUT **否决**；lazy-arm **保留** | P12：≤6 bit LUT 0.35% op；arm-only same-group = 6.49% A |
| **V2-D** ungated dataflow | **否决（本版新增）** | A/F=15–17% ⇒ 全组执行 = 5.9–6.6x tree op |
| **V2-N** gated normalization（推荐） | **执行** | 只做“消除 op、不新增 field/广播”的变换 |

### A.4 推荐：V2-N

保留 v1 的执行模型（g192、maskor、lazy-pre、commit-changed），在 EIR 上做三类
**消除型**变换，再交给现有 emitter：

1. **case 链折叠**（新）：`mux(eq(x,0),c0, mux(eq(x,1),c1, ...))` → 表查找。
   P15 census：8,188 条链、55,608 eq+mux（**43.9% F**）、95.6% 全常量；
   动态可省 11.8–17.9% A。先做 **L≥8 全常量**（139 条链 = 5.5% A）。
2. **extension folding**（P14-A）：去掉冗余 `zext/sext`，静态上限 −9.8% F。
3. **lazy-arm inlining**（P12-D2A）：same-group 单用 arm-only 节点内联进 `?:`，
   6.49% A。

为什么这次不是“又一轮 A”：这三项都**减少** op，不把 op 搬到 field，也不增加
activity 广播。P7 b4f4 的失败正是因为 A −14.3% 的同时 field compare/广播
增加了同样的量；V2-N 没有这个抵消项。

### A.5 预期区间与概率（判断）

| 情景 | 内容 | plain | PGO | 概率 |
|---|---|---|---:|---:|
| 保守 | 只有 ext-fold + L≥8 表 | 3.45–3.65 | 2.65–2.80 | 30% |
| 基准 | + L=3 表 + lazy-arm | 3.20–3.40 | 2.45–2.65 | 50% |
| 上限 | 表/rodata 不伤布局，全量通过 | 3.00–3.20 | 2.30–2.45 | 20% |

- **plain ≤3.3：约 55%**；≤3.0：约 25%。
- **PGO ≤2.6：约 65%**；≤2.5：约 45%。
- 规划中位数：plain **3.30 s**、PGO **2.55 s**。

依据：每拍总指令 ≈ A(21.5k) + field 开销(8.5–10k) + dispatch/commit(~1k)
≈ 31–32.5k。上表的节省是 3.9k–7.5k 条指令（12–23%），按“wall ∝ 总指令”
折算；P7 commit-changed（约 5.6k 条/step 换 17% wall ≈ 0.1 ns/op）是这个
弹性的直接证据。风险是 case 表的 `.rodata`/间接分支。

---

## B. 候选架构（数据结构与代价）

### B.1 V2-A：predicate 提取 + 融合树（否决）

数据结构：`eq(x,const)` / case-select mux 强制物化为 node，组仍 g192，字段只放
谓词。代价：一个跨 G 个组、U 个使用点的谓词，从 U 次 2-op 重算变成 1 次计算 +
1 store + U 次 load + **k 个 activity word 的广播**（k 实测均值 1.6–2.8）。

实测等价物：P7 §5b b4f4，F 98,092（−22.5%）、fields 5,337（+136）、
A 16,524（−14.3%）、prefix **1.0011x**。否决。

### B.2 V2-B：per-node/20–50 + 每组函数（否决）

P9 实测（200k，3 轮）：g192 inline 1.0000；g192 每组函数 0.993；g96 0.925；
g64 0.864；g48 **0.688**。机制是每组固定开销随组数线性增长（g48 的 active
groups 397.5/cycle vs g192 136.5）。GSIM 的单位问题见附录 C。否决。

### B.3 V2-C：LUT + lazy mux（部分保留）

LUT：P12 D1-B，按 bit support ≤4/6/8 的 node 只有 136/194/211 个，≤6 bit 覆盖
444 / 126,536 = **0.35%**，不可达。lazy-arm：P12 D1-A，mux 本身已惰性，但
1,177 个 arm-only 物化节点 eager 求值（18.6% A），其中 same-group + single-use
的 84 个节点 = **1,278 ops/step = 6.49% A** 可内联。保留后者。

### B.4 V2-D：ungated（否决，本版修订）

原论证“87.8% 静态 op 每拍执行”把 cut edges 当成了静态 op。正确口径：

```
ungated tree ops/step = F = 126,536
A (full)              =  21,550   -> 5.87x
A (prefix)            =  19,320   -> 6.55x
```

即使门控的 field compare/广播全免（约 8.5–10k ops/step），也补不回多出的
~105k tree ops。ungated 在结构上就不可能过 G2。**删除，不做原型。**

### B.5 V2-N：gated normalization（推荐）

**不新增 IR 语义**，只在 EIR 树上做三种可逆变换，并给 emitter 一个 opt-in 的
`v2_table` 渲染：

```
case 链  -> {"op":"v2_table","width":w,"args":[selector],
             "entries":[const...],"default":const}
lazy arm -> 把 {"node":id} 替换成 node.expr（仅 same-group、单消费者）
ext-fold -> 删除 zext/sext（宽相等、zext(zext)、zext(const)、eq(zext,const)）
```

数据结构代价：

- case 表：`entries` 是常量，表放 `.rodata`；每条 L≥8 链 ≤ 32×8 B，139 条
  ≈ 18 KB，可接受；L=3 批量是 7,905×32 B ≈ 253 KB，必须单独 screen。
- lazy-arm：不增字段，只把节点求值移进 `?:` 的 arm；要求 same-group（否则要
  搬 field/activity）。
- ext-fold：纯删除，无新增。

---

## C. 决策树与 go/no-go

```
M1  E3 修复 + 等价测试 + ext-fold + case L>=8 表         (200k)
     ├─ 非 bit-identical ───────────────► 停，修语义
     ├─ F 降 <10% 或 prefix <+2% ───────► 只保留 lazy-arm，M2 取消
     └─ G1 通过 ──► M2 全量 V2-N（L=3 表 + lazy-arm + 全 ext-fold）
                       ├─ prefix <+8% ──► 停，v1 + M1 增量
                       └─ G2 通过 ─────► M3 全 NPC + image2 + 3 轮 A/B
                                            ├─ plain <1.13x 或 PGO <1.07x -> no-go
                                            └─ G3 ──► M4 默认/归档
```

**G1（M1）**：200k `1d40202d...` 全等；13/13 fixture；F −≥10%；prefix ≥+2%。
**G2（M2）**：200k 全等；prefix **≥+8%**（硬门槛）；`.text` ≤ +5%；rodata 单列。
**G3（M3）**：full `0a299bbf...` + image2 `9a43e64a...`；plain ≥1.13x、
PGO ≥1.07x；`.text`/compile/RSS。
**G4（M4）**：承诺线（3.3/2.6）达成才切默认；stretch 只记录。

---

## D. 复用组件

| 组件 | 处理 |
|---|---|
| G1 extractor / EIR builder / schema / flatten | 不动；flatten 增加 `v2_table` 回 lowering（仅测试用） |
| `group.py`（g192） | 不动 |
| `gen/eir/codegen.py` | 默认逐字节不变；新增 `--v2-cases` opt-in 渲染 `v2_table` |
| `gen/eir/opt.py` | **修复 re-cut 语义**（附录 D），M1 的前置 |
| `gen/v2/passes.py` | 新增 ext-fold / case / lazy-arm |
| `gen/v2/pipeline.py`、`codegen.py` | 保留骨架；M2 复用 |
| `rt/helpers.inc` / ABI / port 命名 | 不动 |
| `bench/p8_ab.py`、`bench/p9_screen.py`、golden harness | 不动 |
| MT 线 | 不复用（T=2 0.78x） |

重写量：passes ~400–600 行，emitter opt-in ~80–120 行；不是新执行后端。

---

## E. 里程碑（5 天）

### M1（Day 1）：E3 修复 + 等价测试 + ext-fold + L≥8 case 表

- 复现 E3 的 re-cut 丢表达式，修 `_inline_single_use`/`_dce` 的一致性问题。
- 新增 `tests/v2_equiv.py`：fixtures + 短 NPC trace 的 flatten+interp 等价。
- `gen/v2/passes.py`：ext-fold（安全子集）+ case 表（仅 L≥8、全常量、dense、
  width ≤64）。
- `gen/eir/codegen.py --v2-cases`：把 `v2_table` 渲染成 `static const` 表 +
  bounds/default；默认关闭，`cmp` 验证默认输出不变。
- 产出：F/M/fields、200k 3 轮 A/B、13/13 fixture、UART sha。
- **门 G1**。

### M2（Day 2–3）：全量 V2-N

- 放开 L=3 表（先 screen `.rodata`/`.text`，再决定是否全量）、lazy-arm、完整
  ext-fold（eq(zext,const) 等）。
- 一个 chunk 先行验证语义，再全模型；200k 3 轮。
- **门 G2（+8%）**。

### M3（Day 4）：全 NPC + image2 + 3 轮 A/B

- plain LTO / PGO+v3 各 3 轮；5 个模型对照；记录 `.text`、rodata、RSS。
- **门 G3**。

### M4（Day 5）：默认决策

- plain ≤3.3 且 PGO ≤2.6 → 切默认（`--v2-cases` 成为默认，保留 `--no-v2`）；
  否则 v1 不动，写 `V2-REPORT.md`。

---

## F. 风险与回退

| 风险 | 停止条件 | 回退 |
|---|---|---|
| case 表 `.rodata`/间接 load 伤 cache | M1 prefix <+2%，或 M2 `.text`+rodata >+8% | 只保留 L≥8 |
| ext-fold 语义错（signed/宽度） | 任一 UART 字节不同 | 缩小到 zext(zext)/zext(const) |
| L=3 表 253 KB 拖慢 | M2 prefix <+8% | 放弃 L=3，保留 L≥8 |
| E3 修复引入回归 | fixture/trace 不等价 | 不用 E3，passes 直接作用于 frozen EIR |
| PGO 收益缩小 | M3 PGO <1.07x | 承诺线降级，记录 |

所有新代码在 `gen/v2/` + `--v2-cases`；v1 默认 `cmp` 逐字节不变；不合并
master；失败删除分支即回 `3a1f501`。

---

## G. 接口骨架

已落地：`gen/v2/{README,IR,pipeline,codegen}.py`、`tests/v2_smoke.py`。
M1 新增 `gen/v2/passes.py`：

```python
def ext_fold(eir): ...          # 返回新 eir，纯删除
def case_tables(eir, min_len=8, max_width=64): ...  # 生成 v2_table 树
def lazy_arms(eir, groups): ... # same-group 单用 arm 内联
```

`v2_table` 树节点（只存在于带 `--v2-cases` 的处理路径）：

```json
{"op": "v2_table", "width": 32, "signed": false,
 "args": [{"node": 123}], "entries": [{"const":"0",...}, ...],
 "default": {"const":"0",...}}
```

`flatten.py` 把它 lowering 回 eq/mux 链，保证 interp 等价可测。

---

## 附录 A：P15 只读测量

### A.1 宽度/构成

| 指标 | 值 |
|---|---:|
| tree ops F | 126,536 |
| 宽度 ≤8 bit | 91.6% |
| 宽度 =1 bit | 52.5% |
| eq / mux / slice / zext | 29,248 / 39,320 / 17,116 / 12,463 |

### A.2 field/activation tax

| 指标 | 值 |
|---|---:|
| fields | 5,201 |
| field eval/cycle (full) | 1,083 |
| field change/cycle | 147 |
| activation word-OR/step (prefix) | 1,602 + 168 same-word |
| 估算 field 开销 | ~8.5–10k ops/cycle（A 的 40–47%） |

### A.3 case 链（`bench/v2_case_census.py`）

| 指标 | 值 |
|---|---:|
| 链 | 8,188 |
| eq+mux | 55,608 = 43.9% F |
| 全常量 | 7,831（95.6%） |
| 静态省（switch/table） | 37.5% / 31.0% F |
| 动态省（switch/table） | 17.9% / 11.8% A |
| 按长度 | L=3 66.7%，L=31 20.4%，L=15 10.6% |
| L≥8 | 139 条，5.5% A |

动态权重来自 P1 的 g320 group entries，只用于排序；selector 分布非均匀，
(L+1)/2 是近似。

### A.4 E3 现状（附录 D 详述）

F 126,536→47,414、M 9,324→5,262、fields→1,886、groups→336、`.text`
1,071,733→771,654；但 200k banner 第 71 字节从 `*` 变 `X`，**不保语义**。
`--no-inline --no-extract` 保语义但几乎不减 F。大降幅来自 re-cut，不可用。

---

## 附录 B：87.8% 勘误（精确定义）

上一版写的是：

```
21,549 / 24,553 = 87.8%   # A / C
```

其中 C 是 `groups.g192.json` 的 `cut_edges`（跨组依赖边），与静态 op 数无关。
正确的是：

```
A / F = 21,549.8 / 126,536 = 17.03%   (full image)
       19,319.9 / 126,536 = 15.27%   (200k prefix)
```

即每拍执行 15–17% 的静态 tree op，gating 跳过 83–85%。若全组无条件执行，
tree op 变成 126,536/step，是现在的 5.87x（full）/6.55x（prefix）。这是
V2-D 被删除的唯一依据，也是“A 不是 wall proxy”与“A 仍占每拍 2/3 指令”两个
说法的分界：**A 本身是 21.5k 条指令，占总量 ~31k 的 2/3；但 F 是 126.5k，
不能拿 F 当分母去估 wall。**

## 附录 C：GSIM 单位的来源与方法

- `SuperNodeMaxSize = 35`：`gsim/src/main.cpp:72` 的默认值；比较的是
  `super->member.size()`（`graphPartition.cpp:95`），`member` 是 `Node*` 列表，
  每个 `Node` 带一棵 assign tree（`Node::assignTree`），所以 35 是 **node 数**。
- 238 ENodes/unit：P13 `FE-CENSUS.md` 的 “Gating granularity” 表，GSIM Final：
  48,063 materialized nodes / 5.13 ENodes per node / 1,033 supernodes。
  计算：`48,063 / 1,033 × 5.13 = 238.4` ENodes/unit。
- 这是 **post-optimization Final** 的数；TopoSort 阶段的 supernode 数不同
  （1,033 是 Final），但量级一致。无论哪个阶段，GSIM 的 gating unit 都比
  v1 g192（~160 ops）更粗，而不是“20–50 ops”。

## 附录 D：E3 re-cut 语义 bug（M1 必读）

复现：

```sh
python3 -m gen.eir.opt --eir out/eir/npc.eir.json --out /tmp/opencode/v2/npc.opt.eir.json --no-c
# group + codegen + clang 后跑 200k:
#   uart sha != 1d40202d...，banner 第 71 字节 '*' -> 'X'
```

对照：`--no-inline --no-extract`（只做 simplify+cse+dce）→ bit-identical，
M/F 几乎不变。因此大降幅来自 `_inline_single_use` / `_extract_repeats` /
`_bound_all` 的 re-cut 交互，不是常量折叠。M1 先修这里，并加
`tests/v2_equiv.py`（flatten + interp）防止再次静默丢值。

## 附录 E：复现

```sh
python3 bench/v2_analysis.py \
  --nodes-csv /home/abc/gsim-sv-proto-p1/bench/results/stage3/p1/full.nodes.csv \
  --out bench/results/v2/census.json
python3 bench/v2_case_census.py \
  --groups-csv /home/abc/gsim-sv-proto-p1/bench/results/stage3/p1/full.groups.csv \
  --out bench/results/v2/case.json
python3 tests/v2_smoke.py
```
