# Verilator 活动位（necessary-signal）实验全记录

最后更新：2026-12-04
维护说明：本文档记录从可行性实验到多线程集成的全部过程、数据、结论、代码落点与当前状态。后续只要结论、数据或分支/PR 状态发生变化，会直接修改本文件，并在文末“变更记录”追加一行。

---

## 0. 结论摘要（先看这里，2026-12-06）

**当前最好结果（EIR + P14b g128；同场交错 gate，master `795c6b7`）**：

| 配置 | microbench | vs GSIM | variant 4x | vs GSIM | CoreMark5 | vs GSIM |
|---|---:|---:|---:|---:|---:|---:|
| Verilator 默认 GCC | 12.57 s | 0.225x | 14.24 s | 0.223x | 49.41 s | 0.216x |
| Verilator clang 重编 | 9.93 s | 0.285x | 11.16 s | 0.285x | 38.66 s | 0.277x |
| GSIM 1T | 2.8286 s | 1.000x | 3.1733 s | 1.000x | 10.6945 s | 1.000x |
| EIR plain g128 | 3.4900 s | 0.811x | — | — | — | — |
| **EIR BOLT g128** | **2.7682 s** | **1.022x** | 3.1748 s | 1.000x | **10.5145 s** | **1.017x** |
| **EIR PGO g128** | **2.6588 s** | **1.064x** | **3.0538 s** | **1.039x** | **10.0053 s** | **1.069x** |

PGO g128 在 primary 上**同场快 GSIM 6.0% wall（1.064x 吞吐）**：5 轮区间
[2.6293, 2.6867] vs [2.7980, 2.8617]，不重叠。GSIM 中位会随 session 波动
（本场 2.8286，P14 g192 场 2.872），所有倍数都以各自同场区间为准。BOLT g128 也快 2.2%；
variant 与 CoreMark5 的 PGO 分别快 3.9% / 6.9%，区间均不重叠；
所有 cell UART/halt/cycles bit-identical。

对 Verilator-clang：3.74x / 3.65x / 3.86x；对 Verilator-GCC：4.73x / 4.66x / 4.94x。

**数字口径（重要）**：同一配置在不同阶段会不同，跨小节看到不同 wall 不是矛盾：

| 阶段 | PGO primary | BOLT primary | GSIM primary（同场） |
|---|---:|---:|---:|
| P8/P11（旧模型） | 2.927 s | 3.040 s | 2.827–2.872 s |
| P14 g192 | 2.780 s | 2.875 s | 2.872 s |
| **P14b g128（当前）** | **2.6588 s** | **2.7682 s** | **2.8286 s** |

GSIM 中位随 session 在 2.827–2.872 波动；倍数只按同一场的区间比较。
Verilator 数字来自 P14 gate，未在 P14b gate 重跑；对 Verilator 的 3.7x/4.7x
是跨 session 近似，PGO/BOLT 对 GSIM 才是同场交错结果。

**单线程有效杠杆**：EIR 表达式树 + fusion（20.3 -> 5.9 s）、maskor 分支激活（5.9 -> 5.25）、
g192 重扫（5.25 -> 5.02）、lazy-pre + commit 候选表（5.02 -> 4.16）、clang（->3.89）、
LTO（->3.78）、casefold（->3.66）、g128/chunk4（->3.49）、clang PGO+v3（->2.66）。

**已判定 no-go**：sub-cone/per-node gating、代数缩减、bit-level、reset 慢路径、
op-class 成本模型、小组+每组函数、字段缓存/压缩、布局/大页/预取/热重排、
MT 空间划分（0.78x）、RepCut（上限 1.19x）、lazy-arm、LUT、SWAR。
根因（P18 更正）：表达式行占每步约 57% 指令，受 issue/fetch 限制（L1i 2,642 miss/步、取指 165 KB/步）；A 不是 wall 代理。

**并行**：NPC 是活动波前，静态空间划分和 RepCut 都不成立；可分区设计（32 独立 bank）
T=4 2.85x、T=8 4.02x，作为 opt-in 发布。

**跨设计（负结果）**：P17 XiangShan M2 已 bit-identical（404 B UART、293,571 cycles），
但 `-O1` 455.1 s，比 Verilator 慢 5.45x；M3 因容量压力停止。
P21 Rocket：EIR 36.467 s，比 Verilator 慢 1.96x、比 GSIM 慢 6.64x（wall），
且模型不正确（内存写丢失）。跨设计性能没有成立。

**项目状态（2026-12-06）**：master `795c6b7` 冻结为 NPC 结果；P10/P11/P14/P14b/P18/P19
已收尾，P15/P17/P20/P21 作为实验/负结果分支保留。
下一阶段是否启动“通用引擎重设计”见第 21 节（讨论稿，未启动）。

---

## 1. 术语

| 术语 | 含义 |
|---|---|
| 超级节点（supernode） | 一组一起求值的语句，共享一个活动位 |
| 活动位（activity bit） | 标记该超级节点本拍是否需要求值 |
| seed | 每拍都执行、不能被跳过的组（输入无法证明来自已知写者、含控制流、写外部可见变量等） |
| register-gated | 由 NBA 寄存器变化位驱动的组 |
| producer / successor | 生产者组写变量，后继组读这些变量；生产者变化时激活后继 |
| hoist | 把 clocked 块中的纯计算拆到独立块，便于 gate |
| 影子值（shadow） | 上一个 tick 的值，用于无分支比较 `chg \|= (v != old); old = v;` |
| ACT / NBA / ICO | Verilator 的求值区域：ACT=组合/下一值计算，NBA=非阻塞提交，ICO=顶层输入组合逻辑 |
| **EIR** | **Expression-tree Intermediate Representation，表达式树中间表示**：node 是物化值，其单次使用链是一棵显式表达式树；group/活动位/codegen 都在 node 上做 |
| v1 IR | G1 提取器输出的扁平 IR（vars/ops），是 EIR 的输入与语义参考 |
| group | EIR 上的分组单位；g192 表示每组最多 192 个 tree op（约 795 组） |
| maskor | 分支化的字段激活：`if (chg) active_word |= mask`，用比较代替逐位分支 |
| P7 | lazy-pre（跳过空 pre settle）+ producer-side commit 候选表 |
| BOLT | LLVM 的后链接优化器，做 block/function 重排（plain LTO 1.270x） |
| PGO | Profile-Guided Optimization：先跑训练集收集 profile，再重新编译 |
| MT | Multi-Threaded：owner-map 分区 + 每拍 activity 同步；可分区设计 2.85–4.02x |
| RepCut | 复制辅助分区：用冗余计算换同步；在 NPC 上因波前负载不均 no-go |

---

## 2. 背景与文献

- GSIM（DAC 2025，arXiv 2508.02236）：单线程 RTL 仿真器。三层优化：
  - 超级节点层：增强 Kernighan 划分，保护出度 1、入度 1、同前驱兄弟；
  - 节点层：冗余节点消除、内联/提取成本模型、reset 慢路径、onehot 模式识别；
  - 位级：used-bits 分析，拆分宽节点。
  - 论文数据：XiangShan Linux 7.34x，Rocket CoreMark 19.94x；活动因子约 4.61%。
- ESSENT（ASPLOS'23）：necessary-signal simulation，单线程。
- RepCut（ASPLOS'23）：ESSENT 的多线程版本，用冗余计算换同步开销。
- 关系：GSIM 与 RepCut 是 ESSENT 的同源兄弟；GSIM 不做 MT（`--threads` 只并行解析）。
- 许可：GSIM 仓库无 LICENSE，只能按论文重写，不能拷贝代码。

---

## 3. 环境

- 机器：24 核 Linux x86-64，g++ 16.2.1，Verilator 5.055 devel。
- 编译：Verilator `-O3`；生成模型 `-O3`。
- 测量：`steady_clock` / `time.perf_counter()`，每个配置 5 次取中位数（部分实验 3 次或 7 次，文中注明）。
- 基准 checksum 用于验证开/关结果一致。

---

## 4. 阶段 0：可行性微基准

### 4.1 目的

在改 Verilator 之前回答：Verilator 形态的 `-O3` 直线代码，加 guard + 影子比较后，在低活动率下是否真的更快，盈亏平衡点在哪。

### 4.2 方法

独立 C++ 程序，复刻 `_eval` 形态：

- 4096 个信号（一半 32-bit，一半 1-bit），每组私有输入；
- 每信号 1–3 个依赖、1–3 个整数/位运算；
- 按 16/32/48/64 个信号分组，组间 DAG；
- 2,000,000 周期，5 次中位数；
- 四个变体：base、guard-only、分支式影子比较、无分支影子比较；
- 每个配置跑完后 `memcmp` 校验状态一致。

### 4.3 数据（组 = 48 信号）

| 活动率 | baseline ns/cycle | 分支比较 | 无分支比较 | guard-only |
|---:|---:|---:|---:|---:|
| 0.1% | 765 | 165x | 184x | 211x |
| 0.5% | 758 | 44x | 75x | 98x |
| 1% | 757 | 24x | 46x | 63x |
| 5% | 751 | 4.0x | 10.8x | 15.9x |
| 20% | 762 | 0.84x | 2.9x | 4.8x |
| 50% | 759 | 0.27x | 1.04x | 2.0x |
| 100% | 752 | 0.40x | 0.57x | 1.04x |

### 4.4 关键发现

- 盈亏平衡：约 16%（分支）/ 52%（无分支）。
- 影子比较必须无分支。`if (t != old) old = t;` 会为每个信号生成数据相关分支，比较成本从 22ns 涨到 140ns。
- 最优组大小约 48；16 太细导致 guard 次数过多，64 持平。
- 5% 活动率开销分解：有用计算 54%、影子比较 32%、guard 14%。
- 基线是取指受限的（4096 信号约 53–72KB 代码 > 32KB L1I），对活动位有利。

### 4.5 真实模型实验（任务 B）

- 256 lane、每 lane 9 个运算、稀疏 one-hot 使能；Verilator 5.054 基线 443.8 ns/cycle。
- 手工改生成 C++ 加 guard + 影子比较：只有 **1.21x**。
- 原因：每 lane 一个 guard 太细，检查开销吃掉了跳过 254/256 的收益；且该设计 80% 时间在顺序寄存器更新。
- 教训：第一次补丁打在死代码上（`stl_comb__TOP__0` 在 2M 周期只调用 2 次），DFG 已经把逻辑搬走。

报告：`/home/abc/gsim-probe/REPORT.md`

---

## 5. 单线程实现（PR #9474）

### 5.1 架构

- 在 `V3Sched::schedule` + `transformForks` 之后运行 `V3Activity`；
- 找到 `_eval_body__act` 及其“单调用、无副作用、void”的 callee；
- 把每个 callee 按依赖聚类切成超级节点（默认上限 48 条赋值）；
- 顶层 scope 新增：
  - `__VactBits`：每个超级节点 1 bit；
  - `__VactChg`：无分支变化标志（每个函数一份）；
  - `__VactOld_*`：被跟踪变量的影子值；
  - `__VactInit_*`：每个函数首次调用时置全活跃（不设 `noReset`，由 `_ctor_var_reset` 清零）。
- 组结构：
  - 组首 `if (__VactBits[w] & mask) { ... }`；
  - 每条顶层语句后 `chg |= (sig != old); old = sig;`（只对后继读取的输出）；
  - 组尾 `if (chg) { __VactBits[w2] |= succMask; }`。

### 5.2 seed / 保守规则

以下情况组恒活跃（seed）：

- 读到无已知写者的变量（顶层输入、跨域无写者）；
- 读到外部可写变量（`public`、`mod-public`、`public_flat_rw`、`inout`、DPI 写）；
- 读到不可跟踪类型（4-state、unpacked aggregate、class、queue、string）；
- 组内含控制流（if/case/loop/fork/disable）；
- 写外部可见或 trace 变量；
- 同区域更晚写者、写者未知、单输入前驱超过 8 个。

### 5.3 选项

| 选项 | 默认 | 说明 |
|---|---|---|
| `--opt-activity` | 关闭 | ACT 活动位总开关 |
| `--opt-activity-group` | 48 | 每组赋值上限（隐藏） |
| `--threads > 1` | — | 单线程 PR 中直接不生效 |

### 5.4 数据（4096 级链，500k cycles，单线程）

| 活动率 | off ns/cycle | on ns/cycle | 加速 |
|---:|---:|---:|---:|
| 1% | 3217.4 | 122.0 | 26.38x |
| 5% | 3215.9 | 253.5 | 12.68x |
| 10% | 3218.9 | 415.7 | 7.74x |
| 20% | 3220.1 | 749.6 | 4.30x |
| 50% | 3216.0 | 1727.8 | 1.86x |
| 100% | 3218.0 | 3363.2 | 0.96x |

5% 时：87 个超级节点、0 个 seed、1 个 register-gated、4095 个被跟踪变量、2 个插桩函数。100% 时插桩开销约 4.5%。

#### 临时默认开启本地验证（TEMP，2026-12-04）

为回应 wsnyder 的 RTLMeter 请求，临时把 `m_optActivity` 默认设为 true（TEMP commit `f000e0d30`），用 1024 级链、500k cycles、15 次中位数做本地 sanity check：

| 活动率 | off | on | 相对 |
|---:|---:|---:|---:|
| 5% | 0.620 s | 0.109 s | 5.70x |
| 100% | 0.648 s | 0.693 s | 0.936x（慢 6.4%） |

- checksum 一致（5% `044f4e25`，100% `e91e3bb3`）；
- 5% 时 22 个 supernode、1 个 register-gated、21 个 tracked variable；
- 这是缩小版基准，绝对值不能和 PR 的 4096 级链直接比；
- RTLMeter run `47338956044` 在 execute 前被取消，没抓到；本地 RTLMeter 抓到了下面的挂死。

#### RTLMeter 本地复现：默认开启挂死（BlackParrot:1x1:hello）

- off（`--no-opt-activity`）：verilate 6.10 s，execute 0.045 s，PASS；
- on（默认开启）：verilate 6.02 s，execute 挂死 1858 s，无输出，手动杀掉；
- on stats：45 supernodes、42 seed、3 register-gated、0 tracked variables；
- 疑似原因：3 个 register-gated 组没有 tracked variable / change bit，永远不被激活，设计停住；
- 处理：TEMP 提交 `f000e0d30` 已 revert（`e4fe41a72`），#9474 保持 default-off/opt-in；
- 结论：默认开启在真实设计上不安全；必须先修 gating 安全性，再谈默认开启或 RTLMeter 性能。

### 5.5 测试

```text
t_opt_activity_basic / _basic_off / _high / _pipe / _trace
t_opt_activity_array / _public / _wide / _group_bad
```

覆盖：开/关一致、首轮全活跃、public 输入、unpacked array、7/33/65/95 位宽、trace VCD 对比、非法组大小错误。

---

## 6. PR #9474 记录

### 6.1 状态

```text
PR      #9474 Add experimental single-thread activity-driven ACT evaluation
base    master
branch  123Onetwothree123:feature/activity-single
head    e4fe41a72（TEMP revert）；状态 CLOSED（2026-12-04）
关闭原因：本地 RTLMeter 发现默认开启会挂死；代码/分支保留，后续工作转到 #9479。
```

### 6.2 17 条 review 及处理

| # | 问题 | 处理 |
|---:|---|---|
| 1 | 缺文件头算法说明 | 补 supernode/seed/register-gated/producer/successor/activity bit 定义 |
| 2 | visitor 命名与 banner | 改为 `ActivityAccessVisitor` 等并加注释 |
| 3 | `m_trackedOutputs` 未使用 | 用它限制只比较后继读取的输出 |
| 4 | `__VactInit_*` 先读后写 | 改用 `newInitTemp`，不设 `noReset` |
| 5 | `newSetWord` 与 `newOrWord` 重复 | 合并 |
| 6 | 多余的 `atomp` | 删除 |
| 7 | barrier 行为与描述不符 | barrier 独立成组且恒活跃，修正描述 |
| 8 | public 输入未保守 | 新增 `isExternallyWritable`，读到时设 seed |
| 9 | `forceSeeds` 全局过保守 | 删除，改为按 reader 标记 unsafe |
| 10 | `ActivityVisitor` 多余 | 删除，直接构造 instrumenter |
| 11 | 选项错误缺测试/标点 | 加 `_bad` 测试和 golden，消息加句号与引号 |
| 12 | 文档措辞 | 改为 “Experimental, for internal use only.” |
| 13 | 统计断言用范围 | 改成精确值 |
| 14 | 测试命名 | 改为 `t_opt_activity_*` |
| 15 | 缺非字对齐/宽位宽 | 补 7/33/65/95 位宽 |
| 16 | 缺 aggregate 路径 | 补 unpacked array 测试 |
| 17 | trace 只查统计 | 改为开/关 VCD 对比 |

### 6.3 CI 失败与修复

1. **vltmt 统计断言失败**：`vltmt/t_opt_activity_high` 找不到 `Activity, Supernodes`。原因：`--threads > 1` 时 pass 禁用、无统计。修复：`if not test.vltmt:` 包裹统计断言；`t_opt_activity_pipe` 加 `-Wno-UNOPTTHREADS`。
2. **dist 风格检查失败**：
   - `t_dist_cpp_members`：`m_reads` 等成员缺注释 → 给全部成员加描述注释；
   - `t_dist_docs_style`：`--opt-activity` 文档排序 → 移到 `--no-order-clock-delay` 之前。
3. **覆盖率**：94.98%（530/558 行）。标签 `pr-blocked: fix-dev-coverage` 来自旧的 dist 失败；覆盖率本身可能仍需补测试到 100%。

---

## 7. 多线程探索（失败路径，按轮次）

### 7.1 逐组跨线程活动位

- 实现：每个超级节点一个 `std::atomic<uint32_t>`，跨 MTask `fetch_or`；
- 内存序：`publish(release)` / `waitFor(acquire)`；
- 数据（512 bank、5%）：

| 配置 | ns/cycle |
|---|---:|
| off1 | 1107 |
| off2 | 1749 |
| off4 | 2197 |
| on1 | 1035 |
| on2 | 4523 |
| on4 | 5579 |

- 结论：on2/off2 ≈ 0.39x，负收益。

### 7.2 归因实验

- 跳过率 **0%**：group test = group run；
- 原子 no-op 无改善；guard 恒真无改善；
- 主要开销是 shadow + 寄存器变化跟踪：串行 +1600 ns/cycle，并行放大到 +2515；
- seed 62.7% / 82.4%；
- trigger 本身每 cycle 已唤醒约 93% 的组；
- ACT 15%，NBA 76%。

### 7.3 聚类分组

- 改为按依赖连通分量切组，barrier 独立成组；
- 跳过率 26.1%，但组数 868、seed 55.2%；
- on2 ≈ off2（7443 vs 7462），中性。

### 7.4 重 cone 基准（mtbench7）

- 32 cone × 1536 级，10% 使能；
- NBA 活动版输出错误（`83c2839d` vs `293b803b`），且慢 45%（25036 vs 17211 ns/cycle）；
- 结论：NBA lowering 后无法可靠覆盖。

### 7.5 MTask 粗粒度 + ACT 侧比较

- 在 ACT 侧比较 `__Vdly__` 与寄存器，决定 NBA MTask 是否执行；
- mtbench7 上可比较的 `vdly/reg` 对为 **0**；
- 保守完整覆盖时所有 MTask 恒活跃，跳过率 0；放宽覆盖会漏写。

### 7.6 强制 `__Vdly__`

- 新选项 `--opt-activity-vdly`，在 `V3Delayed` 中保留 pre/post 拷贝；
- 强制 67 个寄存器；
- 数据：

| 配置 | ns/cycle |
|---|---:|
| off1 | 12581 |
| vdly1 | 12545 |
| onvdly1 | 12646 |
| off2 | 8372 |
| vdly2 | 8240 |
| onvdly2 | 8437 |

- 结论：只保留拷贝，RHS 仍在 NBA，中性偏慢。

### 7.7 调度后 RHS hoist

- 想把 `x = RHS` 拆成 `__VactNext = RHS`（ACT）+ `x = __VactNext`（NBA）；
- 安全候选为 0：ACT trigger 不覆盖 NBA trigger、RHS 读 NBA 内更早写者、非阻塞语义混合。

### 7.8 调度前 hoist 到 always_comb

- 新 pass `V3ActivityHoist`：把纯 RHS 提升成 `always_comb` 临时变量；
- 正确，但新 comb 被调度到 ICO，ACT 活动位不覆盖；
- 收益中性。

- 提交：`b7364cccc Add experimental activity hoisting pass`

---

## 8. 调度层集成（关键突破）

**阅读提示**：8.x 是按时间顺序的实验记录，所有数字都是当时版本的测量。
后续 pass 和参数会改变模型，所以同一配置在不同小节会有不同 wall
（例如 PGO 2.93 -> 2.78 -> 2.66）。当前最佳只看第 0/10 节；
历史小节保留原数字，用于复现当时的结论。

### 8.1 强制 hoisted 计算进 ACT

- `V3SchedPartition::partition` 加 hook：

```cpp
bool toAct = lvtxp->color();
if (const AstAlways* const alwaysp = VN_CAST(lvtxp->procp(), Always)) {
    toAct |= alwaysp->activityNext();
}
```

- `AstAlways` 新增 `m_activityNext`，默认 false；hoist pass 打开时设置；
- 计算进入单线程 ACT，可被活动位跳过。

数据（32 bank × 1536 级，20k cycles）：

| 线程 | off | both | 加速 |
|---:|---:|---:|---:|
| 1 | 0.756 s | 0.080 s | 9.45x |
| 2 | 0.396 s | 0.050 s | 7.92x |
| 4 | 0.211 s | 0.035 s | 6.03x |
| 8 | 0.126 s | 0.035 s | 3.60x |

问题：both 基本不随线程下降（6.8→7.3ms），ACT 单线程执行，等于用并行度换跳过率。

### 8.2 放回 NBA，块级 gate（真正 MT）

- 删除 ACT 强制 hook；
- hoisted 块按默认 coloring 留在 NBA；
- `V3OrderCFuncEmitter` 把每个 hoisted 进程拆成独立 CFunc，标记 `activityBlock`；
- 每个块一个活动位，块入口 `if (bit) { ... }`；
- 寄存器变化位由 commit CFunc 产生（`chg |= (new != old)`），跨拍激活；
- 同拍依赖由 exec graph 的边保证；
- MT 下每个块一个 atomic word，单线程用紧凑 word。

数据（20k cycles）：

| 线程 | off | both | 加速 |
|---:|---:|---:|---:|
| 1 | 0.752 s | 0.079 s | 9.5x |
| 2 | 0.389 s | 0.050 s | 7.8x |
| 4 | 0.209 s | 0.035 s | 6.0x |
| 8 | 0.138 s | 0.038 s | 3.7x |
| 16 | 0.095 s | 0.044 s | 2.2x |

统计：35 个 hoisted 块、49152 条计算语句、84.9% 的块求值被跳过。

### 8.3 固定开销优化（commit `5366e2c17`）

问题：早期 both 在 2 线程后饱和，每拍固定开销：258 个无条件 NBA 提交、514 个活动位检查/清除。

优化：

- MTask 级快速路径（聚合活动位）；
- generation/seen 变化比较，减少全量清零；
- compact 门控，减少每拍检查；
- 新增 `t_opt_activity_mt_compact` 测试。

结果：both 1→8 缩放从 1.2x 提升到 2.4x；both8 约 33–38ms。

### 8.4 NBA input-gating MVP 与 RTLMeter（#9479，2026-12-05）

gating 挂死修复（`97efba405`）：

- 根因：`--timing` 下延迟 `initial` 被 lowering 成 `_eval_initial__TOP__Vtiming__*` 协程；`collectOnceFuncs()` 把它误判为“只执行一次”的 writer，依赖它的 NBA group 只等 register change bit，寄存器不变时永远不激活。BlackParrot 在 t=200 进入零时间死循环。
- 修复：initial/static/final 根函数含 coroutine 时不再归入 `m_onceFuncs`；非 seed group 必须有 producer 变化跟踪或 register change bit，否则降级 seed；新增 `t_opt_activity_timing`。
- 本地 RTLMeter `BlackParrot:1x1:hello` off/on 均 PASS。

NBA input-gating MVP（`7c21c7b20`，`--opt-activity-nba`，默认关闭）：

- 对 post-schedule NBA CFunc 顶层语句建读写依赖图，union-find 连通分量作为一个活动区域；
- 区域入口比较读取值 vs shadow，首调用强制运行；成本模型要求 body/instrs ≥ 16× gate；
- impure/4-state/aggregate/多 writer/MT 等保守 seed；
- 统计：Input-gated NBA functions / supernodes / seed groups。

RTLMeter（同机、同编译选项，execute time）：

| case | off | --opt-activity | + --opt-activity-nba |
|---|---:|---:|---:|
| BlackParrot:1x1:hello | 44.8–45.8 ms | 42.2 ms | 41.0–41.6 ms（+8–9%） |
| BlackParrot:1x1:dhry | 17.65–17.70 s | — | 17.62–17.69 s（持平） |
| VeeR-EL2:default:hello | 16.0–16.4 ms | — | 16.0–16.5 ms（噪声内） |
| HammerBlade:2x1:hello | 41.0–42.8 ms | — | 47.8–49.5 ms（-13%） |

统计：BB hello 34 个 input-gated 函数、4 个真正 gated 区域、2994 个 seed；VeeR 36/1；HB 8/6。verilate：BB hello 5.0→5.2 s，dhry +2%。

结论：

1. 默认关闭的 NBA input-gating 在 BB hello 上有 8–9% 收益，但 HammerBlade 回退 13%；当前静态成本模型不能预测高活动区域。
2. 下一步先做 BB/HB 活动分布统计 + 自适应/运行期关闭，再把连通分量收缩迁入 V3Dfg/V3OrderGraph；位级拆分和 reset 慢路径随后。

### 8.5 Adaptive gate 与 OrderGraph 失败（#9479，2026-12-05）

HammerBlade 回退根因（插桩统计）：

- HB 2x1 hello：6 个 gated 区域，其中 5 个连续运行 8 次后被判定为 hot（56/731/732/739/740），总 skip 1395 次；区域 2547 单独 skip 1177 次；
- BB 1x1 hello：4 个 gated 区域（529/828/834/2314），总 skip 6680 次，仅 16 次 hot-disable；
- 静态 `body/gate` 比无法预测区域是否每拍活跃，HB 的 5 个区域几乎每次运行，比较开销纯亏损。

Adaptive gate（`f19dd8358`）：

- 每区域状态：`disabled` 1 bit、`run` 8 bit、`epoch` 16 bit；
- 连续运行 8 次 → disabled，跳过输入比较直接执行 body；
- disabled 每 1024 次调用重新启用并清空计数；
- 任何一次 skip → `run` 清零，保证“连续运行”；
- 条件 `disabled || changed` 短路；
- `27772336a`：区域自己写的值不再作为比较输入（单写者检查保证安全）。

RTLMeter 配对中位数：

| Case | off | + NBA gating | 结果 |
|---|---:|---:|---|
| BlackParrot:1x1:hello | 42.0 ms | 41.36 ms | 约 +2.2% |
| BlackParrot:1x1:dhry | 17.85 s | 17.57 s | 约 +1.5% |
| HammerBlade:2x1:hello | 44.6 ms | ratio 0.975 | 约 +2.5%（回退消除） |
| VeeR-EL2:default:hello | 15.06 ms | 15.06 ms | 持平 |

- 全部 PASS，checksum 正常；
- verilate 开销：BB +3~6%，HB +2%，VeeR +4%；
- 统计：BB 34 函数/4 区域/1294 input bits/2374 body instrs；HB 8/6/836/1421；VeeR 36/1/146/631。

OrderGraph 图级原型（失败，已回退）：

- 在 `V3Order::order` 的 nba 阶段对变量做 union-find，连通分量 + same-read-set sibling contraction；
- 但 OrderGraph 顶点是整个 process，不是语句级值节点，合并粒度太粗；
- `t_opt_activity_nba` 中 region 合并把 seed/impure 语句卷进同一组，gated supernodes 从 1 变成 0；
- 原型补丁保留在 `/tmp/opencode/activity-graph-prototype.patch`，未进入分支。

下一步：

1. 在 process 内建语句级 CFG/DFG（组合用 V3Dfg，clocked 用 CFG 数据流）；
2. 在语句图上做 GSIM 硬收缩（outdeg=1、indeg=1、同前驱 siblings）；
3. 对连通分量做 boundary-cost Kernighan/贪心切分，再映射到 `V3Activity` 的 region id；
4. 保留当前 post-schedule 实现作为对照，图级版本另设实验开关。

### 8.6 第三轮：once-writer 修复与分区/位级回退（#9479，2026-12-05）

- `819dcad2f Keep non-coroutine initialize writers one-shot`：上一轮 coroutine 修复过保守；现在只跳过 coroutine 本身，其他 non-coroutine initial 子函数仍算 once-writer；协程写入的变量仍因 writer 未知安全回退 seed；`t_opt_activity_timing` 通过。
- 语句级 CFG/数据流分区（`--opt-activity-partition`）：BB/HB/VeeR 切出 114/57/26 个 component、587/221/323 个 region，但 gated supernode 数没有增加（仍 4/6/1）；HB/VeeR 约慢 8%，BB dhry 约慢 0.6%。已回退，补丁 `/tmp/opencode/activity-partition-prototype.patch`。
- 位级 used-bits（`--opt-activity-bits`）：512-bit 合成 case gated 0→1，BB gated 4→9，但 execute 慢 0.7–1%；HB/VeeR 持平/略慢；10000 cycle 宽总线合成 case 也未跑赢 off。已回退，补丁 `/tmp/opencode/activity-bits-prototype.patch`。
- 当前 RTLMeter 数据与上一轮一致：BB hello +2.2%、BB dhry +1.5%、HB +2.5%、VeeR 持平。
- 结论：post-schedule 的语句级分区/位级拆分进入平台期；切分必须在 `V3Split` 之前、并带 region ownership 约束，否则只产生 seed 区域。下一轮优先做 **P1 MT dispatch 剪枝**（已知低活动 8T/16T 有很大空间），pre-V3Split 分区作为次级时间盒实验。

### 8.7 P1 MT dispatch 剪枝（#9479，2026-12-05）

提交：`0722e45d5` MTask activity predicates + `38d083df7` thread-local heuristic。

实现：

- `V3Activity::addCompactMtaskGates()` 额外生成 `bool <mtask>__active(void*)`；
- `AstCCall::activityFuncp()` 挂到 `AstExecGraph`，`V3EmitCExecGraph` 输出 `Vertex::m_activep` 和 graph `hasActivity`；
- `vl_invokeExecGraph()`：trigger mask 后按 active predicate 过滤；
  - 0 个活跃顶点 → 直接返回，不 `addTask`；
  - 活跃 ≤2 或活跃 static cost ≤ `serialCost` → 调用线程按拓扑序串行跑活跃顶点；
  - 否则原并行 dispatch；
- 串行执行时每个顶点重新检查谓词，避免 dispatch 后变 active 漏跑；
- 每线程 leaky bucket 自适应扫描跳过，避免高活动率下每次扫描所有谓词；
- `--prof-exec`（serialCost=0）保持原路径。

基准（32 bank × 512 级链，20k cycles）：

| 配置 | off | activity+hoist 无 P1 | + P1 | P1 vs noP1 |
|---|---:|---:|---:|---:|
| 10% / 8T | 26.28 ms | 27.33 ms | **15.28 ms** | **-44.1%** |
| 10% / 16T | 38.07 ms | 38.07 ms | **19.42 ms** | **-49.0%** |
| 50% / 16T | 42.00 ms | 51.29 ms | 50.56 ms | -1.4% |

- checksum：10% `72463e00`，50% `08a1d380`；
- 35 个 compact NBA supernodes、15 个 MTask active predicates；
- 10%/8T 超过 MVP 门槛；10%/16T 接近 2x；50% 下 activity 本身仍净开销，P1 只消除约 1.4%。

RTLMeter：

- BB hello --threads 2/4、HB --threads 2、VeeR --threads 2 全部 PASS；
- 但真实 case 当前 `Compact NBA supernodes = 0`、`MTask active predicates = 0`，P1 走原路径、无性能变化；
- 下一步必须把 activity 谓词扩展到非 compact `__VactBits`/group 路径，或每 MTask 一位活动状态，真实 RTL 才能受益。

测试：全部 `t_opt_activity_*`、`t_opt_activity_mt* --vltmt`、dist、clang-format 通过；`--prof-exec` 路径单独验证。

### 8.8 非 compact MTask 谓词与真实 RTL 覆盖（#9479，2026-12-05）

提交：`f481424b0 Add non-compact MTask activity predicates`。

实现：

- 为非 compact MTask 生成 `<mtask>__active()`：递归扫描 MTask body，只接受 plan 调用、`if`/`begin`、`mtaskId`/`endOfThreadMTask`；
- 任一 plan group 为 seed/input-gated，或存在未计划的 always-active callee，则不生成 predicate，该 MTask 视为 always active；
- predicate 读取相关 `__VactBits` word/mask，MT 下沿用 atomic 访问；
- 安全收紧：vertex 级选择性剪枝只用于 compact graph；非 compact graph 只做整轮 early-return，不单独跳过 MTask；混合图保守关闭。

测试：

- `t_opt_activity_mt` 断言非 compact predicates = 2、graph 为 `true, false`，保留 `$display/$finish` always-active MTask；
- 新增 `t_opt_activity_mt_idle`：全 gated、无 seed、无 always-active 副作用，en 关闭后空闲 2000ns，仍输出 `RESULT 20 20` 并结束，覆盖整轮 early-return；
- 全部 `t_opt_activity_*`、`t_opt_activity_mt* --vltmt`、dist、clang-format、`--prof-exec` smoke 通过。

合成 P1 回归：

| 配置 | off | activity + P1 | 变化 |
|---|---:|---:|---:|
| 10% / 8T | 26.74 ms | **14.36 ms** | **-46.3%** |
| 10% / 16T | 39.71 ms | **19.48 ms** | **-50.9%** |

checksum 全部 `SUM 72463e00`；compact graph 仍 `true, true`，vertex 剪枝保留。

RTLMeter：

| Case | Threads | MTask predicates | Non-compact | 结果 |
|---|---:|---:|---:|---|
| BlackParrot:1x1:hello | 2 | 0 | 0 | PASS |
| BlackParrot:1x1:hello | 4 | 0 | 0 | PASS |
| HammerBlade:2x1:hello | 2 | 0 | 0 | PASS |
| VeeR-EL2:default:hello | 2 | 0 | 0 | PASS |

原因：真实 MTask 都包含未被 activity 计划的 always-active callee（典型如 `_nba_sequent__TOP__0` 寄存器快照/提交 prologue），保守规则因此不生成 predicate；没有 predicate 就没有 early-return / vertex 剪枝，真实 case 无 >5% 改善。

下一步：处理真实 RTL 的 always-active prologue（把纯本地 `__Vdly__` 快照归入 activity plan，或拆 MTask），再评估 P4 私有 seen/owner 布局；pre-V3Split 分区仍未启动。

### 8.9 真实 RTL prologue 分析：无可安全剥离（#9479，2026-12-05）

在严格内存限制下只做只读分析，没有大规模重编译。

BlackParrot 1x1（21 个非 compact MTask）：

- 3 个纯本地 `__Vdly` snapshot 候选：`_nba_sequent__TOP__285/331/373`；
- 全部无法安全剥离：
  - `nba_mtask7`：`_TOP__289` 写 `__Vdly`，被 `_TOP__375` 读取，后者 owner 是 `nba_mtask18` → 跨 MTask 状态依赖；
  - `nba_mtask10`：`_TOP__332` 是 seed/input-gated plan group，MTask 必须始终运行；
  - `nba_mtask18`：`_TOP__374` 是 seed/input-gated plan group。
- 其余 always-active callee 被 `$display/$finish/$stop`、非纯语句、写非 internal/temp、写非 `__Vdly`、跨 MTask reader 拒绝。
- 统计：candidates = 3，stripped = 0，remaining = 3。

HammerBlade 2x1：candidates = 2，stripped = 0；仍有 48 个 seed supernode。
VeeR-EL2：candidates = 0；12 个 seed supernode。

方案评估：

- A（纳入 activity plan）：prologue 输出不是激活 body 的源头，独立 gating 会让 body 活跃时 prologue 不跑；跨 MTask reader 还有状态传递；
- B（拆 always-active prologue + gated body）：候选 MTask 的非纯部分正是 seed group，拆开后 seed 仍须每轮运行，gated body 很小或无 body；
- C（predicate 只 gate body）：被跨 MTask `__Vdly` reader 或 seed group 阻断。

结论：不能在 `V3Activity` 事后猜安全性。要拿真实 RTL 收益，必须在 **V3Order/V3ExecGraph 生成阶段**把 always-active prologue/seed 与 gated body 拆成独立顶点并显式建依赖，属于独立的大改动。

RTLMeter 诊断（`--nExecute 1`，threads 2）：

| Case | MTask predicates | Candidates | Stripped | Execute | 结果 |
|---|---:|---:|---:|---:|---|
| BlackParrot:1x1:hello | 0 | 3 | 0 | 0.0561 s | PASS |
| HammerBlade:2x1:hello | 0 | 2 | 0 | 0.0457 s | PASS |
| VeeR-EL2:default:hello | 0 | 0 | 0 | 0.0160 s | PASS |

没有 predicate，因此不做无意义的 off/on 性能对比。内存全程稳定（22GB→21GB available），无 commit/push，HEAD 仍 `f481424b0`。

### 8.10 MTask split 设计评审（#9479，2026-12-05）

设计笔记：`/home/abc/gsim-probe/MTASK-SPLIT-DESIGN.md`

结论：MTask split 不是 `V3Activity` 的局部改动，而是分区器/ExecGraph 级改动：

- 唯一安全拆分点：`V3Order` 的 MTask contraction **之前**；contraction 之后变量级数据流已变成 MTask 级边，无法安全重定向；
- 拆分后 prologue/seed 顶点沿用 trigger mask、always-active；body 顶点加 activity predicate；出边必须按“reader 实际读的是 prologue 还是 body”重定向；
- 新顶点需要独立 ExecMTask ID、mask、cost、线程调度，并重新跑静态线程调度；
- 跨 MTask `__Vdly` reader 使 body 不能简单跳过；seed 本身就是有效工作时，拆完没有 body 可剪；
- 非 compact activity bit 可能在 dispatch 中传播，需要 fixed-point 或稳定位证明。

当前候选：BB 3 个纯本地 prologue、0 个可安全剥离；HB 2/0；VeeR 0/0。即使完成拆分，BB 也拿不到 `MTask active predicates > 0`。因此本轮无代码修改、无 commit/push；HEAD 仍 `f481424b0`，内存全程稳定。

下一步替代方案（按优先级）：

1. **reset 慢路径**：独立于 predicate，GSIM 节点级优化，真实设计可能直接受益；
2. pre-V3Split 分区：在 contraction 前把 always-active prologue/seed 与 activity body 分到不同 LogicMTask；
3. 运行时 fixed-point dispatch：解决非 compact 同轮活动传播；
4. 选择“大稳态 body + 小 always-active prologue”的 case，先验证 P1 的真实收益，再决定是否投入分区器改造。

### 8.11 Reset 慢路径设计评审（#9479，2026-12-05）

设计笔记：`/home/abc/gsim-probe/RESET-SLOWPATH-DESIGN.md`

结论：GSIM 式全局 reset slow path 在 Verilator 中不是局部优化，需要同时改 reset 提取、写优先级、`V3Order` 边、`V3Activity` 后继激活、MTask/ExecGraph：

- 同步 reset：handler 必须在正常 commit 之后覆盖寄存器，并让同周期读者/组合逻辑/public/trace 看到 reset 值；现有单 writer 模型不支持。
- 异步 reset：需要在 reset 边沿和时钟边沿都运行，不能只做“每 reset 信号一次”。
- initial/noReset/4-state：reset 值可能是 X/Z、数组/结构体或非纯表达式；fast path 在 reset 期间执行还可能触发断言/display/DPI。
- 多时钟/多 reset 域：没有唯一正确执行点，必须按 domain 复制。
- 后继激活：当前 runtime 只有静态 trigger mask 和 activity predicate，没有“动态唤醒所有后继”的机制；reset 时绕过 activity 剪枝又会失去收益。

可安全落地的局部变换只剩“同一 always block 内合并 reset 分支”，仍是每个 always block 一次检查，不是 GSIM 的每 reset 信号一次，且没有可证明的 >5% 收益。

本轮无代码修改、无 commit/push；HEAD 仍 `f481424b0`；内存稳定。下一步优先做 P4/P3 这类运行时开销优化，或 pre-V3Split 分区设计。

### 8.12 P4 私有 seen/owner 布局：无可测收益（#9479，2026-12-05）

尝试内容：

- `__VactRegGen` 按 writer MTask/owner 分组；
- `__VactSeen` 按 consumer MTask/owner 分组；
- 每个 owner 的 word block 从 64B 边界开始，补齐到 16 words；
- stats：`Activity, Compact generation words`、`Activity, Compact seen words`。

16T、activity+hoist、checksum 一致：

| Benchmark | Baseline | P4 | 变化 |
|---|---:|---:|---:|
| 32 banks × 512 ops，20k cycles | 33.53 ms | 34.33 ms | +2.4% 更慢 |
| 64 banks × 8 ops，20k cycles | 7.50 ms | 7.78 ms | +3.8% 更慢 |

原因：

- 64×8 每个 owner 只有 1 个 reg/seen word，padding 到 16 words 后，64 个有效 word 膨胀到 624 个；
- cache footprint/TLB 压力增加；false sharing 不是这两个 benchmark 的瓶颈；
- 算术或无条件 group 执行仍占主导，P4 的同步开销优化不可见。

P4 已回退；patch `/tmp/opencode/p4-private-seen.patch`，记录 `/home/abc/gsim-probe/P4-PRIVATE-SEEN.md`；HEAD 仍 `f481424b0`，无 commit/push。下一步：P3 非 compact 去 shared atomic RMW（先设计/内存序证明），或 pre-V3Split 分区。

### 8.13 P3 非 compact 去 atomic RMW 设计评审（#9479，2026-12-05）

设计笔记：`/home/abc/gsim-probe/P3-NONCOMPACT-ATOMIC-DESIGN.md`

结论：当前非 compact `__VactBits` 的每个 group 位是**多写者**：

1. ACT entry 根据 `__VactRegBits` `fetch_or`；
2. 每个同区域 predecessor group 运行后 `fetch_or` successor mask；
3. seed plan 启动时 `fetch_or`；
4. first-call init `fetch_or`；
5. owner group 自己 `store(0)` 清位。

因此不能简单改成 `gen[G]++`。per-edge generation 需要：

- 每个 `(producer, target group)` 一个 generation word；
- producer 唯一 writer；
- consumer 私有 `seen`；
- 每条跨 MTask activity edge 必须被 ExecGraph 静态调度/`publish()`/`waitFor()` 排序。

前三项可做；第四项目前 `V3Activity` 没有记录 owner/edge，`m_succs` 来自变量 dataflow，但 MTask contraction 后没有显式 owner/edge 校验，不能证明所有 NBA producer→consumer 都有 release/acquire 关系。直接改 plain generation 有 C++ data race 风险。

可选的 restricted ACT-only generation 只覆盖 `!seed`、`!inputGated`、`succs.empty()`、有 `regInputs` 的 group，覆盖太窄，当前 BB/HB/VeeR 预计达不到 5%。

本轮未写原型、无代码修改、无 commit/push；HEAD 仍 `f481424b0`；内存稳定。下一步：先给 `Group` 增加 owner/producer 元数据并验证 ExecGraph 排序，或转向 RTLMeter 瓶颈分析决定更高 ROI 的方向。

### 8.14 图级 activity 外提原型（B 方案，2026-12-05）

分支：`experiment/activity-graph`（worktree `/home/abc/verilator-activity-graph`），base `feature/activity-mt` f481424b0。
提交：`96c734312` / `6e0c73da7`，默认关闭，已 push，未开 PR。

实现 `V3ActivityOutline`（`--opt-activity-outline`）：

- 在第一次 `V3Split` 之前扫描 clocked `AstAlways`；
- 把 pure、可比较、单写者、RHS 不读 clock/blocking 临时量的 NBA RHS 外提成 `__VactOut_*`，原 NBA 只保留 commit；
- GSIM 风格硬收缩（outdeg=1、indeg=1、同前驱 siblings、同 target）+ 拓扑序一维 DP 做 region 划分；
- region 变成独立 `activityNext`/`activityOutline` 块，`V3Split`/`V3ActivityHoist` 跳过；
- `V3Activity` 对 outlined NBA 使用 input-gated shadow compare + adaptive disable；
- MT 构建直接跳过，不改 MTask/ExecGraph 语义。

RTLMeter：

| case | threads | baseline | outline | 结果 |
|---|---:|---:|---:|---|
| BlackParrot:1x1:hello | 1 | 0.041 s | 0.041 s | 中性 |
| BlackParrot:1x1:cmark | 1 | 17.036 s | 17.506 s | **-2.8%** |
| VeeR-EL2:default:cmark | 1 | 29.196 s | 29.395 s | **-0.7%** |
| HammerBlade:2x1:hello | 1 | 0.0413 s | 0.0423 s | -2.5%（启动主导） |
| BB/VeeR/HB hello | 2 | — | 同 baseline | MT 跳过 outline |

覆盖：

- BB cmark：外提 939/2992 条 NBA、3751/8110 条 NBA RHS 指令（约 46% 的 NBA RHS），但只占总图成本约 **1.4%**；
- VeeR cmark：只外提 60/2415 条 NBA、97/8726 条指令（约 1.1%），多数 NBA RHS 被 ROI 过滤。

结论：**NBA-only 外提不够**。真正贵的是 `_nba_comb`/ICO/ACT 的组合云；继续调 NBA RHS 的组大小/ROI 不可能达到 >5%。按 go/no-go 停止，不进入位级拆分/MTask region 收缩。

下一步优先级：

1. 把 region 外提/分组扩展到组合逻辑（`always_comb`/continuous assign 的纯 cone）；
2. 或改用 `V3Dfg` 的 FF-boundary cone 做 supernode；
3. 再之后才是 reset 慢路径和位级 used-bits。

测试：`t_opt_activity_outline`、`t_opt_activity_basic`、`t_opt_activity_nba`、`t_opt_activity_mt`、`t_opt_activity_high`、dist 相关通过；未跑全量 regression。资源：`-j2`，available 最低约 14GB，无 OOM。

### 8.15 B 第二轮：组合云成本分解与整块 marking（2026-12-05）

用 `--prof-cfuncs` + gprof，剔除 `mcount` PLT 开销后的非 PLT self time：

| 类别 | BB cmark | VeeR cmark |
|---|---:|---:|
| `_nba_comb` | **38.3%** | **36.8%** |
| `_nba_sequent` | **43.7%** | **41.5%** |
| `_act_*` | 3.3% | **21.8%** |
| `_eval_body_*` / `_eval_*` | 20.3% | 8.5% |
| `_stl_comb`（settle） | ~0%（2 次调用） | ~0%（1 次调用） |

关键发现：

- 巨大的 `_stl_comb`（BB 771 KiB / VeeR 438 KiB）是冷代码，不是热点；
- 热点是 `_nba_comb` + `_act_comb`，BB 约 42%、VeeR 约 59%；
- 每个 `_nba_comb` block 约每 eval 调用一次，是无条件求值，适合 activity gating；
- 但 `_stl_comb` 会作为 settle replica 写同一批组合输出，破坏单写者 ownership；
- FF 边界在 DFG 后仍然清晰，但 source-level block 已被拆成大量小 `cont_assign`，适合 FF-boundary cone 而不是整块 marking。

新增 `--opt-activity-comb`（默认关闭，隐藏）：

- 在 `V3ActivityHoist` 之后、`V3Delayed` 之前扫描纯组合 `AstActive`；
- 对 pure、单写者、comparable、无自环、无副作用的 `AstAlways` 直接打 `activityNext`/`activityOutline`，不移动语句；
- V3Activity 对 ACT/NBA outlined 组合块走 input-gated 单 group 路径；
- 安全版要求每个输入是 clocked 寄存器或 primary input，并允许 `_stl_` 作为同一组合函数的 replica writer；
- MT 构建直接跳过。

RTLMeter：

| case | threads | 配置 | wall | 相对 baseline |
|---|---:|---|---:|---:|
| BlackParrot:1x1:cmark | 1 | baseline | 17.036 s | — |
| BlackParrot:1x1:cmark | 1 | NBA outline | 17.506 s | -2.8% |
| BlackParrot:1x1:cmark | 1 | comb seed-only（195 块） | 17.281 s | -1.4% |
| BlackParrot:1x1:cmark | 1 | comb safe（21 块 / 1504 指令） | 17.485–17.609 s | -2.6% ~ -3.4% |
| BlackParrot:1x1:cmark | 1 | comb all inputs | 63k clocks 后 FAIL | 不可用 |
| VeeR-EL2:default:cmark | 1 | baseline | 29.196 s | — |
| VeeR-EL2:default:cmark | 1 | NBA outline | 29.395 s | -0.7% |
| VeeR-EL2:default:cmark | 1 | comb safe（20 块 / 5212 指令） | 28.719 s | +1.6% |

结论：

- 195 个组合块直接按全部输入 gate 会在 BB 上功能失败：输出同时被 `_stl_comb` settle replica 写，且 `_nba_comb` 读多级组合信号；没有 settle-aware ownership 时，跳过 normal block 会留下旧值。
- 安全子集覆盖太小：BB 21/3824 块、1504/21169 marking 指令；VeeR 20/3033 块。
- VeeR +1.6% 仍未达到 >5%，且单次运行有约 1% 噪声；按停止条件停止整块 combinational marking。

提交：`4465bf0ab Add experimental combinational activity regions (#9479)`；分支 `experiment/activity-graph`，默认关闭，已 push，未开 PR，未动 #9479。

下一步优先级：

1. **V3Dfg FF-boundary cone**：按 FF 边界切 cone，叶子是寄存器，天然避开 settle replica/多级组合输入 ownership 问题；
2. Settle/NBA 显式 region ownership：让 settle 不复制 activity region，或与 normal 共享 activity bit；
3. reset 慢路径 / 位级 used-bits；
4. 不再继续调 block min/ROI。

资源：RTLMeter 编译 `taskset -c 0,1`，内部 `make -j2`；available 最低约 14GB，无 OOM；`/tmp` 曾被 prof/workRoot 填满一次，后续 workRoot 改到 `/home/abc/rtlmeter-work`。

### 8.16 FF-boundary cone 与 GSIM 论文校准（2026-12-05）

FF-cone 原型在 `V3DfgOptimizer` 的 `regularize` 之后、`dfgToAst` 之前，按 driven var
的 driver 依赖做 union-find，得到 FF-boundary region；一个 region/scope 生成一个
`AstAlways`，按 DFG rank 排阻塞赋值；`createSettle` 跳过 activityRegion process；
clocked/hybrid 读集合清理输出进入时钟逻辑的 region；V3Activity 复用 input-gated
单 group，同 region replica 视为 self writer。

| case | 配置 | Regions | Vars | Ops | Unsafe cleared | Gated | wall | 相对 baseline |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| BB cmark | cone 分组，不 gate | 26 | 118 | 916 | 15 | 0 | 17.470 s | -2.5% |
| BB cmark | cone + activity | 26 | 118 | 916 | 15 | 9 | 16.842 s | **+1.1%** |
| VeeR cmark | cone 分组，不 gate | 15 | 84 | 1894 | 0 | 0 | 28.779 s | **+1.4%** |
| VeeR cmark | cone + activity | 15 | 84 | 1894 | 7 | 6 | 30.167 s | **-3.3%** |

结论：FF-cone 分组本身有小幅正收益（VeeR +1.4%），但整 cone input-gated 仍太粗；
VeeR 的 cone 输入变化频繁，shadow/guard 开销超过跳过收益，-3.3%。按 go/no-go
停止 whole-FF-cone gating，不再调 cone max/ROI。

论文精读（arXiv:2508.02236）后的校准：

- 7.34x（XiangShan Linux boot）和 19.94x（Rocket CoreMark）不是对 Verilator 的
  通用倍数；论文自己的 XiangShan SPEC CPU2006 平均只有 **3.72x**（vs 单线程），
  1.18x（vs 8 线程）。
- baseline 不同：GSIM 的 Verilator 输入是 Chisel/FIRRTL 生成的 Verilog，设计规模从
  1 万到 620 万 IR 节点；BlackParrot/VeeR 是手写 RTL，Verilator baseline 更快。
- 绝对速度 sanity check：GSIM 在 Rocket CoreMark 约 `30 KHz × 19.94 ≈ 600 KHz`；
  BB cmark 约 160 KHz、VeeR cmark 约 181 KHz。跨设计/主机不能直接比，但说明
  这两个 case 即使做到 GSIM 的绝对水平，相对提升也 roughly 3–4x，不是 20x。
- GSIM 最大的单项收益是 **supernode 摊薄 active-bit 检查**（BOOM CoreMark：
  536,721 组 → 14,261 组，检查次数 37x 下降，速度 913 Hz → 8,184 Hz）；这个
  baseline 是“每节点 active bit”，Verilator 已经是块级 CFunc 调度，检查已摊薄。
  在 Verilator 块/cone 上再加 gate 是重复摊薄，收益结构性偏低，B1/B2/B3 一致。
- 论文最优 supernode 是 **20–50 个操作节点**；FF-cone 的 VeeR 平均约 126 ops，
  BB 约 35 ops 但分布不均。cone 越大，组内“至少一个节点激活”的概率越高，
  activity factor 越接近 100%，guard 开销越难收回。
- 还没移植的高 ROI lever：**reset 慢路径**（直接打 `_nba_sequent` 43.7%/41.5%）、
  **bit-level splitting**（宽拼接/窄切片，设计相关）；sub-cone gating 是最后选项。
- 下一步应先测每个块/cone 的输入变化率和实际跳过率，再决定是否做 sub-cone；
  成功标准改为绝对速度/5–15% 提升，不再用 7.34x/19.94x 当 go/no-go。

论文笔记：`/home/abc/gsim-probe/PAPER-NOTES.md`。

### 8.17 GSIM 性能攻坚最终结论：merge path closed（2026-12-05）

目标校准：maintainer 明确合并门槛是“真实 workload >2x / 清晰架构路径”，
合成数字不算；5–15% cmark 只是有用改进，不是成功。

**最终结论：没有找到 >2x 的真实场景，也没有安全且 >5% 的 cmark 改进。
WIP 保持默认关闭，保留为 branch/experimental，不推动合并、不发 PR。**

关键数据：

| case/config | wall | 相对 plain |
|---|---:|---:|
| BB plain | 17.942 s | — |
| BB `--opt-activity` | 17.759 s | +1.0% |
| BB WIP whole-cone | 17.380 s | +3.1% |
| BB stable-leaf | 17.19 s 中位 | +4.2%，VeeR FAIL |
| BB safe sub-cone（one CFunc） | 18.012–18.215 s | -0.4% ~ -1.5% |
| VeeR plain | 30.232 s | — |
| VeeR WIP whole-cone | 31.136 s | -3.0% |
| VeeR safe sub-cone（one CFunc） | 30.8–31.4 s | 持平/略负，PASS |
| XiangShan mini-chisel6 cmark plain | 82.801/83.987 s | — |
| XiangShan mini-chisel6 cmark cone | 88.778/83.397/85.300/96.636 s | **-6.5%** |

为什么不是 >2x：

- XiangShan 是唯一 Chisel/GSIM 同款真实设计，但 WIP cone 只有
  1,565 条 gated C++ 语句 / 2,165,183 NBA 语句 ≈ 0.07–0.26% 覆盖率；
  495/569 regions 因输出被 clocked/hybrid 读而被清除。即使 100% 跳过，
  静态上界也远不到 2x。
- W1 测量：BB p_skip 49.6%、VeeR 97.0%；但 VeeR 97% skip 几乎不转化为
  墙钟收益；BB 收益主要来自 5 个近死小组（92 语句，约 2.0%），两个最大
  活跃 region 是纯检查开销。
- 成本模型：`saved = s·p_skip·c_op − check_cost`；BB `c_op/c_compare ≈ 3.3`；
  s=35 的 break-even 需要 p_skip >92%（BB）/ 84%（VeeR）。sub-cone 使
  s↓、check↑，结构性不划算。
- W3 bit-level：安全可拆子集 BB 45 vars / 7531 bit、VeeR 4 vars / 137 bit；
  现有 activity tracked=0，no-go。
- W4 reset：A/B 上限 BB -0.6%、VeeR -0.65%，no-go。
- W2 per-CFunc sub-cone 在 VeeR 功能 FAIL；one-CFunc 版本正确但 BB 回退
  ~4%，无 >5%。

分支/提交：

- WIP 基座：`wip/ff-cone-20261205` @ `65f6174a8`，已 push，默认关闭。
- W1：`experiment/gsim-measure` @ `b24ead332`（测量脚本 + 报告）。
- W2：`experiment/gsim-supernode` @ `53538286b`（正确 one-CFunc supernode，
  默认关闭，测试通过；仅 branch/experimental）。
- W3：`experiment/gsim-bitlevel` @ `f2ea84928`（只读 stats pass，no-go）。
- W4：无源码提交。
- 集成：`experiment/gsim-perf` @ `65f6174a8`，未 merge 任何实验分支。
- #9479 工作树未动；无 PR、无评论、无 force-push。

报告：`GSIM-PERF-FINAL.md`、`GSIM-PERF-MERGE-EVIDENCE.md`、
`GSIM-PERF-MEASURE.md`、`GSIM-PERF-BITLEVEL.md`、`GSIM-PERF-RESET.md`、
`W2-SUPERNODE-NOTES.md`、`GSIM-PERF-PROGRAM.md`。

剩余方向：单个巨大 driven var 内部的 operation-level 拆分。更危险，
且需要先证明安全覆盖率能支撑 >2x；本程序不再推进。若继续追 GSIM，
那是“SV 图 IR/新后端”级别的项目，不是 bounded port。

### 8.18 Stage 1/2：表达式树 IR 突破（2026-12-05）

Stage 1（flat primitive-op IR + 节点级优化）冻结在 `f98969a`：

| 指标 | Stage 0 | Stage 1 |
|---|---:|---:|
| flat ops F | 137,836 | 98,475 |
| 物化节点 M | 15,510 | 16,672 |
| 跨组边 C | 67,650 | 47,592 |
| groups | 4,698 | 3,580 |
| active ops/cycle A | 12,690 | 10,189 |
| `.text` | 2.07 MB | 1.56 MB |
| 完整 NPC wall | 24.844 s | 20.345 s |
| vs Verilator | 0.56x | **0.64x** |

结论：flat primitive-op IR 把每个 op 都物化，per-op ~1.3–1.4 ns（~4 cycles）；
DCE/CSE/grouping 只能把图缩小 28%，不能解决 per-op 成本。Stage 1 报告建议
下一步用表达式树 IR，把 fusion 作为 IR 契约。

Stage 2（EIR：Expression-tree IR，表达式树中间表示 + fused codegen）冻结在 `129fcea`，master `793067e`：

| 指标 | Stage 1 | Stage 2 |
|---|---:|---:|
| 物化节点 M | 16,672 | **9,324** |
| 跨组边 C | 47,592 | **23,092** |
| groups | 3,580 | 518 |
| active ops/cycle A | 10,189 | 25,082 |
| per-op | ~1.32 ns | **~0.16 ns** |
| `.text` | 1.56 MB | 1.41 MB |
| 完整 NPC wall | 20.345 s | **5.924 s** |
| vs Verilator | 0.64x | **2.15x** |

最终 3 轮交错 A/B（taskset -c 2，同一 image）：

| Simulator | wall median | speedup | correctness |
|---|---:|---:|---|
| Verilator | 12.765 s | 1.00x | PASS |
| GSIM | 2.871 s | 4.45x | PASS |
| **Stage 2 plain `-O3`** | **5.924 s** | **2.15x** | PASS |
| Stage 2 PGO（额外） | 4.344 s | 2.96x | PASS |

Correctness：UART 513 B sha `0a299bbf...`、checksum `201d82f4a3363350`、
halt PC `0x80003aa6`、1,510,403 cycles、good trap；E4 131 项检查全 PASS。

有效杠杆：EIR 表达式树 + fused straight-line C++、g320 大组（518 groups）、
compact per-class dirty commit（7.23→5.92 s）、chunk 4 settle 切分。
无效杠杆：低 F/高 M builder、组内 CSE、旧 switch dirty、PGO+dirty/chunk4 组合。

分支/HEAD：

- master `793067e`（代码冻结 `129fcea`）
- s2-lead `129fcea`
- e1-eir `f919d66`、e2-codegen `f6b9511`、e3-opt `fef3b79`、e4-bench `4de4360`

剩余差距：GSIM 2.871 s，Stage 2 plain 5.924 s，差 2.06x；A=25,082 说明
fusion 降低 per-op 成本，但没有降低 active work。Stage 3 若继续，应针对
active work（activity-aware grouping、EIR pattern、bit-level、single-pass
edge/DCE），而不是继续调 grouping。PGO 依赖同 image 前 200k cycles 的
profile，是额外优化，不影响 plain 2.15x 的结论。

### 8.19 Stage 3：sub-cone 与代数缩减均为负结果（2026-12-05）

Stage 3 目标：从 Stage 2 的 5.924 s / 2.15x 继续冲 4.5 s / 3.5 s / 2.9 s。
最终 Gate 未达成，Stage 2 冻结版仍是最好结果。

Gate 3 轮交错 A/B（隔离 core 2，机器空闲）：

| Simulator | median | min/max | vs Verilator |
|---|---:|---|---:|
| Verilator | 13.098 s | 12.999/13.270 | 1.00x |
| GSIM | 2.973 s | 2.941/2.997 | 4.41x |
| Stage 2 frozen plain `-O3` | 6.144 s | 6.067/6.157 | **2.132x** |

Golden 全部通过（prefix `1d40202d…`、full `0a299bbf…`、checksum
`201d82f4a3363350`、halt `0x80003aa6`、1,510,403 cycles）。主机比 Stage 2 时
整体慢 3–4%，三个模拟器同比例，所以稳定数字是比值 2.13–2.15x。

关键测量：

- **P1 sub-cone 取消**：正确的 per-node gating 只把 A 降 **17.8%**（<20% 门槛；
  62.1% 的进入是全脏，ops 加权 82%）。乐观的 41.8% 直接 seed 界不可 boot：
  跳过 producer 会留下未初始化的 stack local，seed 必须对 producer 边闭合。
  正确的测量原型反而 **慢 80.7%**（11.017 vs 6.096 s），`.text` +25%。
  Phase 拆分：post-edge settle **88.85%**、commit 9.36%、pre 1.78%；
  被跳过的 95.3% 是便宜 op。
- **P3 代数缩减拒绝**：`slice(mux)` pushdown 让 A −8.44%、源码 −14.7%，
  但 wall **+4.07%**、`.text` +2.83%；其余类别 GCC 已折叠。
- **P4 构建 ≤1%**：`-O3` 6.114 s、`-fno-plt` −0.68%、`-flto` +0.34%（噪声）。
  之前 2.30x 的 `-fno-plt` 是 CPU 争用假象。
- **按需输出 no-op**：所有 top output 的独占 cone 只有 6–10 个 tree op
  （F 的 0.005–0.008%，A 的 0.022%）。

根因（已被两次独立实验证实）：per-op 已约 0.5 host cycle（0.156 ns），
**A 不是 wall 的代理**；两个候选分别降 A 8–18% 却都变慢。GSIM 赢在
“每节点字段 + 分支激活 + 约 10x 更少的 elementary ops”，sub-cone 试图把
GSIM 的粒度嫁接到融合后的 per-op 成本上，却输在 stack-local 闭合与 dispatch。

有效/无效清单：

| 杠杆 | 效果 | 状态 |
|---|---|---|
| Stage 2 fusion + dirty commit | 20.3 -> 5.9 s，2.15x | 冻结 |
| PGO | 4.34 s，2.96x | 附录 |
| sub-cone gating | A −17.8%，wall +80.7% | no-go |
| 表达式代数 | A −8.44%，wall +4.07% | 拒绝 |
| 按需输出 / wide / 构建 flags | ≤1% | no-op |

分支：`s3-lead 47c82eb`、`p1-profile 477677b`、`p3-expr c32f7b4`、
`p4-build ea64f85`；master 保持 `793067e`，未合并任何 Stage 3 改动。
报告：`STAGE3-REPORT.md`、`STAGE3-PROGRAM.md`、`bench/build_matrix.py`。

结论：单线程这条路线在现有 execution model 上到顶，稳定 2.13–2.15x
（PGO 2.96x）。要继续提升只剩两个新项目：完整 GSIM 式“每 op 字段 + active bit”
执行模型，或 MT（必须同时给 Verilator MT 基线）。前者已被 Stage 1 的 per-op
结果和 Stage 3 的 sub-cone 原型证明“便宜地做”不成立。

### 8.20 Stage 4：branchless 激活，2.397x（2026-12-05）

Stage 4 补完论文剩下的单线程项，结果只有一项有效：**maskor（branchless field
activation）**。

| item | wall | A | 机制 | 结论 |
|---|---|---|---|---|
| S4-B maskor | **1.1139x**（5 轮）/ 1.1142x（gate 3 轮） | 25,082 不变 | 条件分支 44,216 -> 34,629（-21.7%），影响 post-edge settle 88.85% 与 commit 9.36% 内的 field-change 路径 | **有效** |
| S4-A reset 慢路径 | 1.70% / 2.07% / 6 轮中位 1.99% | 23,064.8 -> 22,741.6（-1.40%） | measurement-only，不合并 | 边界 no-go |
| S4-C bit-level | 未实现 | 运行时 group skip 29.92 ops/cycle = 0.146% A | 24 条 narrow edge 所在组还读 5–147 个 state；pmpcfg/mcountinhibit changes=0 | no-go |
| S4-D op-class 成本模型 | -0.15% | 25,081.9 -> 24,715.6（-1.46%） | 96.3% 重算实例是 eq/mux/and/slice；贵 op 重算仅 ~324 个 = 0.26% F | no-go |

Gate（同轮隔离 A/B，core 6，3 轮，all_ok/isolated）：

| Simulator | median | vs Verilator |
|---|---:|---:|
| Verilator | 12.602 s | 1.00x |
| GSIM | 2.819 s | 4.47x |
| Stage 2 frozen | 5.8515 s | 2.154x |
| **Stage 4 plain `-O3` + maskor** | **5.2517 s** | **2.397x** |

- 相对 Stage 2：**1.1142x（wall -10.25%）**；5 轮复核 1.1139x。
- 把 1.114x 套到 Stage 3 的 6.144 s 也得 ~5.52 s，结论不依赖当前 host 速度。
- `.text` 1,410,415 -> 1,406,383 B；model source 8.37 -> 8.77 MB；RSS +48 KiB；
  compile 59.0 -> 53.0 s CPU。
- Correctness：prefix 80 B sha `1d40202d…`、full 513 B sha `0a299bbf…`、
  GOOD TRAP `0x80003aa6`、1,510,403 cycles；EIR fixtures 13/13。

分支：`s4-lead b033698`（已合入 master）、`s4-act 79ff2c7`、
`s4-reset 211ba4e`、`s4-bits 9a8d736`、`s4-cost fa8967b`。

Stage 4b（已启动）：第二 image 验证 + commit 路径 maskor（预计 1–2%）+
满足条件才翻默认；否则保持 opt-in。

### 8.21 Stage 4b：maskor 翻默认 + g192，2.540x（2026-12-05）

Stage 4b 把 maskor 做成默认，并用新代码形状重扫 group 大小。

**第二 image 验证**（同一 AM microbench 源码复制构建，`BENCHMARK_LIST={qsort,queen,fib,15pz}`，REPEAT=4）：

- image：`bench/data/microbench_variant_test4x.bin`，1,685,195 cycles / 508,168 instr；
- branch vs maskor：UART 逐字节相同、cycles/instr/trap 相同；
- field change-rate：原 image 0.1359，第二 image 0.1330（几乎一致）；
- 隔离 A/B：第二 image maskor+g320 6.7953 -> 5.9880 s（**1.1414x**，3 轮；5 轮 1.1363x）；
- 累计 maskor+g192 vs branch+g320：原 image **1.1626x**、第二 image **1.1914x**。

**commit 路径 maskor：回退**。`--activation-commit=maskor` 实测 **0.7975x（-20.3%）**；reg change 分支只有 5.8–6.0% taken，无条件激活循环更贵。代码与 flag 已移除，只留负结果。

**maskor 下 group 重扫：g320 -> g192**（prefix 3 轮：g192 1.0471x、g128 1.0212x、g256 0.9582x、g96 0.9396x、g64 0.9275x）：

| cap | groups | C | A | G checked/active |
|---|---:|---:|---:|---|
| g320 | 518 | 23,092 | 25,082.9 | 194.7 / 103.7 |
| **g192** | **795** | **24,553** | **21,549.8（-14.1%）** | **266.0 / 136.5（+36.6%/+31.6%）** |

完整 NPC：g192 **5.3729 -> 5.1339 s（1.0469x）**；g128 1.0160x。已采用
`out/eir/npc.groups.g192.json`（sha `2b112c92…`）。这修正了“更小 group 一定更慢”的结论：
在 maskor（分支更少）下，检查成本下降，g192 反而优于 g320。

**默认开关已翻**：`--activation` 默认 `maskor`（`branch` 保留 fallback），默认 group 改为 g192；
两 image 无回归、完整 NPC bit-identical、13/13 fixtures、默认输出与 gate 模型逐字节一致。

**最终 gate（干净重跑，`bench.lock`，wall/user<=1.08）**：

| simulator | wall median | min/max | speedup |
|---|---:|---|---:|
| Verilator | 12.761 s | 12.724/12.920 | 1.00x |
| GSIM | 2.870 s | 2.868/2.887 | 4.45x |
| **maskor+g192** | **5.024 s** | 5.016/5.060 | **2.540x（0.571x GSIM）** |

`.text` 1,457,185 B、model source 8,971,538 B；prefix/full/checksum/halt 全过。
master `7970ffd`（已 push）；原始 Stage 4 结果保留在 `b033698`。

### 8.22 P6：编译器是关键杠杆，clang 2.787x（2026-12-05）

P6 把编译器/代码/存储层面的手段全部实测，唯一有效的是编译器：

| 配置 | wall | vs Verilator | `.text` | RSS | 编译 CPU |
|---|---:|---:|---:|---:|---:|
| GCC `-O3`（基线） | 5.063 s | 2.523x | 1,457,185 | 136,512 KiB | 50.0 s |
| **clang 23 `-O3`** | **4.583 s** | **2.787x** | 1,040,743 | 136,108 KiB | **13.9 s** |
| GCC PGO（200k 训练） | 4.460 s | 2.885x | 1,431,113 | 136,500 KiB | 146.2 s |

- clang vs GCC：5 轮 **+9.49%**；第二 image **+9.44%**，差异稳定。
- GCC PGO 比 GCC plain +12.72%，比 clang 再快 3.60%；clang PGO 仅 +0.24%（回退）。
- `.text` 小 28.6%、编译 CPU 少 3.6 倍，这是 clang 的额外优势。

回退清单（全部 g192+maskor 下实测）：

| 项 | 结果 |
|---|---:|
| 字段宽度压缩 uint8/16/32/64 | -21.49% |
| mem 向量 huge pages | -1.19% |
| state/activity THP（heap） | 对 heap +1.29%，对 stack 净 -0.26% |
| state/activity THP（stack） | -1.62% |
| chunk prefetch | -0.30% |
| settle `hot` 属性 | -0.18% |
| hot-first / cold-first 重排 | -0.95% / -0.90% |
| clang 禁向量化 | -0.46%（无 SIMD 空间） |
| `-march=native` | 3 轮 +1.00%、5 轮 +0.84%，不可移植 |
| `-fno-pie/-fno-stack-protector/-fno-plt` | -0.39% ~ +0.83% |
| BOLT | 工具未安装，跳过 |

正确性：所有候选完整 image UART sha `0a299bbf…`、1,510,403 cycles、GOOD TRAP。
产物：`P6-REPORT.md`、`bench/p6_build.py`、`bench/p6_ab.py`、`bench/p6-negative-options.patch`；
分支 `p6 fd66455`，已合入 master。

### 8.23 P7：commit 候选表，3.23x；PGO 4.29x（2026-12-06）

P7 从调度路径里挖出两个结构性浪费。

**settle 分布（g192，200k，203,827 steps）**：

| 每步 | pre settle | post settle |
|---|---:|---:|
| settle 调用 | 1.000 | 1.000 |
| word checks（100 词） | 100.0 | 100.0 |
| 非空 word | **0.019** | **31.385** |
| 执行 group | **0.023** | **123.086** |
| 执行静态 ops | 4.0 | **19,319.9** |

- 没有定点循环，一次 post pass 排空；pre 是纯空扫描；
- commit 每步评估 **582.8** 个 dirty reg，只有 **24.1** 个变化（4.13%）。

**保留的两项**：

| 项 | 效果 | 说明 |
|---|---:|---|
| `--lazy-pre` | 1.0172x | 跳过空 pre 扫描；`.text` +183 B |
| `--commit-changed` | 1.1732x | 比较移到 producer，commit 只走候选表；`.text` -2.39% |
| 累计 | **1.2122x**（5.0417 -> 4.1616 s） | 第二 image 1.2190x |

**实测 no-go**：worklist（1,770 次维护 vs 200 次检查）、8-word cluster skip（95% cluster 活）、
switch/goto dispatch（-36% / -6.3%）、其他 chunk 大小、热组重排（全镜像 1.0003x）。

**P6 在 P7 默认上的交叉验证（master `defbe40`）**：

| 构建 | wall | `.text` | vs Verilator | vs GSIM |
|---|---:|---:|---:|---:|
| GCC `-O3` | 4.1788 s | 1,421,000 | 3.05x | 0.687x |
| **clang `-O3`** | **3.9015 s** | 1,017,687 | **3.27x** | 0.736x |
| **GCC PGO** | **2.9758 s** | 1,451,865 | **4.29x** | **0.957x** |

- clang vs GCC 从 +9.49% 收窄到 +6.64%，仍确认 clang 为 plain release 编译器；
- PGO 比 clang 再快 23.5%，已经基本追平 GSIM（0.957x）；
- 所有运行 golden UART、GOOD TRAP、1,510,403 cycles 一致。

PGO 是 workload-specific（200k cycles 训练），作为 release 备选，不影响 plain 结论。

### 8.24 P7 翻默认 + clang：3.282x（2026-12-06）

`--lazy-pre` / `--commit-changed` 已翻默认，新增 `--no-lazy-pre` / `--no-commit-changed` fallback；
默认 g192 源码 sha `da14bec0…`，fallback `3fb68096…`；13/13 fixtures 默认路径 PASS。

| build | wall | vs Verilator 12.76 | vs GSIM 2.87 |
|---|---:|---:|---:|
| GCC+P7（5 轮） | 4.1242 s | 3.094x | 0.696x |
| **clang+P7（5 轮）** | **3.8873 s** | **3.282x** | 0.738x |
| P6 独立复核 | 3.9015 s | 3.273x | 0.730x |

- clang 增益 1.0565x（P6 独立 1.0625x，一致）；
- g192 -> clang+P7 累计 **4.9908 -> 3.9123 s = 1.2757x**（3 轮 1.2688–1.2804）；
- `.text` 1,477,337 -> **1,071,733 B（-27.5%）**；
- 第二 image：4.7022 -> 4.4002 s，**1.0674x**，无回归；
- clang 优势从 P6 的 9.49% 收窄到 5.6–6.6%，因为 P7 删掉了 GCC 最吃亏的 583-entry 分支循环。

PGO 仍是 2.976 s / 4.29x（0.957x GSIM），标注 workload-specific 备选。

### 8.25 P5：公平基线与 release（2026-12-06）

P5 给出公平对比：Verilator 生成的 C++ 模型用 clang 重编后，单线程从 12.67 s
降到 **10.01 s**（快 26.6%）。所以对外比较必须用 Verilator-clang 作分母。

| build | wall | vs V-GCC | vs V-clang | vs GSIM |
|---|---:|---:|---:|---:|
| Verilator GCC | 12.6707 s | 1.000x | 0.790x | 0.225x |
| Verilator clang 重编 | 10.0065 s | 1.266x | 1.000x | 0.284x |
| GSIM | 2.8450 s | 4.454x | 3.517x | 1.000x |
| **release clang plain** | **3.9006 s** | 3.248x | **2.565x** | 0.729x |
| **release GCC PGO** | **2.9946 s** | 4.231x | **3.342x** | 0.950x |

多 image（两个配置，vs Verilator-clang）：

| image | cycles | clang | PGO |
|---|---:|---:|---:|
| microbench | 1,510,403 | 2.565x | 3.342x |
| variant 4x | 1,685,195 | 2.501x | 3.240x |
| CoreMark 5 iter | 5,889,515 | 2.612x | 3.510x |

全部 UART/halt/cycles PASS；无 image 回归 >3%。

交付：`release/build.sh`（clang 默认，`--gcc`/`--pgo` 备选）、`release/run.sh`、
`release/benchmark.md`、`release/known-limitations.md`、`release/verilator_clang.sh`、
`bench/data/coremark5-riscv64gc-npc.bin`。master `d1eccde`。

caveat：Verilator-clang 基线是“生成模型用 clang 重编、harness 复用 GCC 对象”的
部分重编；用 GCC 重编同模型的 `.text` 与预编译差 0.06%，12.67 s 可视为 GCC 口径。
clang plain 仍慢于 GSIM（0.73x），PGO 接近（0.95x）。（P8 时点；最终见 8.41。）

### 8.26 MT 负结果与 PGO 泛化（2026-12-06）

**MT 判负。** 795 groups、3,835 个跨 slice field、post settle 每拍多次跨 slice 传播；
每拍 barrier + 原子/缓存行同步，1.51M cycles 后同步成本远大于并行收益。

| 配置 | wall | vs T=1 |
|---|---:|---:|
| T=1 clang+P7 | 3.887 s | 1.000x |
| T=2 skew（最好点） | **5.024 s** | **0.777x** |
| T=2 atomic | 10.871 s | 0.359x |
| T=2 bitmap | 11.640 s | 0.335x |

- 不是“没加速”，是净损失 29%；
- 与 GSIM 的选择一致：GSIM 也是单线程，论文把 MT/RepCut 列为 orthogonal；
- 结论写入 `MT-REPORT.md` 与 release known-limitations，MT 不进入 release。

M1 的最终分解（T=2 K=64，10.871 s）：

| 项 | 时间 | 占比 |
|---|---:|---:|
| barrier（477 ns × 3.17/cycle） | 2.29 s | 21.1% |
| 并行 work（最慢 slice） | 2.02 s | 18.6% |
| 跨 slice cache-line 流量 + 额外 pass | 6.51 s | 59.8% |

- settle 精确 1 pass（1,514,230 次调用，0 leftover/0 反向激活）；
- g192 DAG：91 层、最大层宽 26 → 层同步需 >200 barrier/cycle，淘汰；
- 静态连续分区 77.5% cycle 有空闲 slice → 块循环 K=64；
- plain field（去 atomic）只快 9.6%（9.825 s）；bitmap 去 RMW 反而 11.640 s；
- T=4 的 work+barrier 静态已 2.305 s > G2 2.167 s；不存在 cross<500 且 balance<1.5 的分区；
- 即使 barrier 降到 98 ns，K=64 T=2 仍约 9 s（0.43x），不改变结论。

唯一可能翻盘的方向是不同执行模型（粗 mtask/热点 group 复制/逐 op 持久字段），
需要重做分组与 codegen；当前 EIR 的细粒度动态活动 + 跨核 field 共享是根本瓶颈。
master `50eb191`。

**PGO 跨 image 泛化矩阵**（3×3，A=microbench，B=variant 4x，C=CoreMark 5，
每个 PGO 用对应 image 前 200k cycles 训练；括号为相对同 image GCC plain）：

| train \ test | A | B | C |
|---|---:|---:|---:|
| A | 2.9812 (27.48%) | 3.3948 (27.12%) | 10.9640 (28.62%) |
| B | 2.9956 (27.13%) | 3.4126 (26.74%) | 10.9530 (28.69%) |
| C | 3.0062 (26.87%) | 3.4067 (26.86%) | 11.0889 (27.81%) |

- 同 image 对角线 26.74–27.81%，跨 image 26.86–28.69%，全部 ≥5%；
- 无任何组合回归；相对 clang plain 仍有 22.0–25.3%；
- 结论：**weak workload-specific**，不是 checkpoint-specific，但仍是该 NPC/workload
  family 的 profile，不能外推为通用默认；release 默认仍 clang plain，PGO 备选。

master `cc86bf8`。

### 8.27 融合重扫与字段缓存：单线程冻结（2026-12-06）

**融合策略重扫**（clang+P7，g192，200k prefix，9 个点）：最优 b4f4 仅 +0.11%，
其余 -0.3% ~ -5.0%；默认 `max-expr-ops=64 / budget=6 / fanout=8` 保持不变。

最有价值的单点：budget 4 把 A 从 19,320 降到 16,524（**-14.5%**）、`.text` -2.9%，
字段只 +0.3%，但 wall 持平。这是最强的“A 不是 wall 代理”证据——省掉的激活被
字段 compare/激活条目原样付回。

**chunk-local field caching**（opt-in）：把 settle chunk 内字段 load 到局部、末尾写回。

- chunk 级字段集合：median 443、max 600，**没有任何 chunk 落在 ≤192 字段内**，
  结构上不可行；能缓存的 2 个 chunk 亏 8%，强行 512 亏 47%（寄存器溢出）。
- word 级：最优 word48 仅 +0.08%（噪声）；集合增大后单调变差；live 子集更差。
- 结论：**clang 已自动完成有利的短程字段转发**，显式缓存只增加 load/局部/寄存器压力。

**单线程最终基线**：clang + P7 默认 **3.8873 s / 3.282x Verilator / 0.738x GSIM**；
GCC PGO 2.9758 s / 4.29x / 0.957x GSIM。master `2fa3411`。

### 8.28 Release 定稿：最终 gate（2026-12-06）

默认源校验：`release/build.sh` 在干净目录重建，`model.cpp` sha
`da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398`，
与 P7 翻默认时一致，无漂移。

最终 gate（core 7、bench.lock、3 轮交错）：

| image | config | median s | vs V-GCC | vs V-clang | vs GSIM |
|---|---|---:|---:|---:|---:|
| microbench | clang | **3.8809** | 3.239x | 2.558x | 0.728x |
| microbench | PGO-A | **2.9688** | 4.234x | 3.344x | 0.952x |
| variant 4x | clang | 4.3740 | 3.188x | 2.513x | 0.719x |
| variant 4x | PGO-B | 3.4051 | 4.095x | 3.229x | 0.923x |
| CoreMark 5 | clang | 14.6650 | 3.302x | 2.599x | 0.730x |
| CoreMark 5 | PGO-C | 11.0642 | 4.376x | 3.444x | 0.967x |

参考：V-GCC 12.5687 / 13.9453 / 48.4187；V-clang 9.9288 / 10.9937 / 38.1082；
GSIM 2.8268 / 3.1443 / 10.7010。

- 全部 UART/halt/cycles PASS，无 golden 失败；
- 无 image × 配置回归 >3%；clang 比上一 gate 快 0.5–1.5%，PGO 偏差 ≤0.9%；
- PGO 同 image 增益：vs clang 22.2–24.6%，vs GCC plain 27.0–27.9%；
- `.text`：clang 1,017,687 B；PGO 1,451,865–1,459,481 B；RSS 136.1–136.5 MiB。

交付：根目录 `RELEASE.md`、`release/{README,benchmark,known-limitations}.md`、
`release/{build.sh,run.sh,verilator_clang.sh}`；`build.sh` 已修复为在仓库根运行，
并在 `/tmp` 干净目录验证 clang/PGO 两种构建与 `run.sh`。

限制已写入：MT 负结果、PGO weak workload-specific、Verilator-clang 部分重编 caveat。
master `18185f7`，已 push。

### 8.29 MT 定稿：design-dependent + 合成并行 4.02x（2026-12-06）

MT 重新框定为 **design-dependent**，并作为 release 的 opt-in。

**同线程对比（NPC）**：

| T | MT wall | Verilator 同 T | ratio |
|---|---:|---:|---:|
| 1 | 3.904 s | 12.76 s | **3.27x** |
| 2 | 5.002 s | 9.68 s | **1.94x** |
| 2 vs Verilator T=4 | 5.002 s | 7.01 s | **1.40x** |

- 相对自身 T=1 仍是 0.780x（NPC 判定不适合 MT）；
- 但仍显著快于 Verilator 的同线程，甚至快于 Verilator 4T；
- Verilator 自己的 T=4 对 T=1 也只有 1.80x，说明这是 workload 性质。

**合成并行 benchmark**（32 独立 bank × 1024 级 clocked cone，40,960 ops/cycle，
`cross_fields=0`，逐 cycle FNV 校验）：

| T | cores | wall | speedup | efficiency |
|---|---|---:|---:|---:|
| 1 | 3 | 0.7636 s | 1.00x | 1.000 |
| 2 | 3,4 | 0.4420 s | 1.73x | 0.864 |
| 4 | 3,4,5,8 | 0.2675 s | **2.85x** | 0.714 |
| 8 | 3–12 | 0.2485 s | 3.07x | 0.384 |

- 1536 级（61,440 ops/cycle）：**3.09x / 4.02x**（T=4/T=8）；
- 瓶颈是每 cycle barrier/commit 地板（0.60/0.77/1.53 µs），不是负载不均或跨 slice field；
- T=8 在 1024 级被同步饱和，1536 级升到 4.02x 验证了这一点；
- 不 pin 时 T=8 出现双峰，runner 已把 worker q 钉到第 q 个核。

**release opt-in**：`release/build.sh --threads N`（默认 1，N=1 逐字节不变）、
`run.sh --pin`、`--partition`、`--pgo --threads N`（用 T=N 自身训练）。
NPC T=2 默认 skew map，标注为 least-bad 而非加速点；T=4/T=8 NPC 未覆盖。

产物：`MT-REPORT.md` §9、`SYNTH-MT.md`、`bench/mt/synth/`、`release/*`；
master `e06d445`，T=1 生成源仍 `da14bec0…`。

### 8.30 P8：clang PGO 被低估，2.8703 s 追平 GSIM（2026-12-06）

P8 四项里只有构建类通过；产品源码零改动（`git diff e06d445` 为空）。

| 构建 | full NPC | vs 冻结 | `.text` | RSS | 编译 |
|---|---:|---:|---:|---:|---:|
| 冻结 plain clang `-O3` | 3.8809 s | 1.000x | 1,017,687 B | 136.0 MB | 13.8 s |
| **plain clang `-O3 -flto`** | **3.7841 s** | **1.0256x** | 1,004,785 B | 135.9 MB | 17.9 s |
| 冻结 GCC PGO | 2.9688 s | 1.000x | 1,451,865 B | 136.5 MB | 52.4 s |
| **clang PGO + `x86-64-v3`** | **2.8703 s** | **1.0344x** | 1,433,321 B | 136.3 MB | 18.9 s + 26.6 s 训练 |

- 5 轮交错 A/B，core 13，`wall/user ≤ 1.001`，full/200k/第二镜像 golden 全过；
- **重要修正：clang PGO 不是 P6 记的 +0.24%，实测 +31.3%**（3.8643 → 2.9324，v3 再降到 2.8703）；
- **2.8703 s 与 GSIM 2.8268–2.870 基本持平**（约 0.999x）；
- GCC 所有 `-march` 亏 1.8–2.0%；`v4` 本机 SIGILL；clang PGO+LTO / thin-LTO 慢 4–6%；BOLT 全盘无工具。

四项判定：

| 项 | 结果 | 处置 |
|---|---|---|
| P8-A 构建 | plain `-flto` +1.77%；PGO+v3 比 GCC PGO +3.2% | KEEP |
| P8-B 批量活动传播 | 独立 +1.11%，LTO 下 +0.21%、PGO 下 +0.10%、PGO+v3 下 -1.67% | 不落地（补丁留档） |
| P8-C always-active 组 | 全镜像 8 组 99.75%，body 7.4–13.1 KB，去掉 bit test -0.63% | 回退 |
| P8-D 选择性字段压缩 | class-0 字段仅 41 KB/136 MB；全窄 -20.4%、冷字段 -0.15%、窄+fanout1 -11.5% | 回退 |

结论：单线程模型源码冻结，剩余收益来自编译器选择；clang PGO+v3 与 GCC PGO 同级，
待跨 image 泛化矩阵确认。分支 `p8 c77b67d`。

### 8.31 P8 收尾：PGO 跨 image 稳定，最终两个构建配置（2026-12-06）

**clang PGO 3×3 矩阵**（各 image 前 200k 训练，`-march=x86-64-v3`，9 组合全 PASS）：

| train \ test | A microbench | B variant | C CoreMark5 |
|---|---:|---:|---:|
| A | 2.8886 (+34.3%) | 3.2617 (+34.8%) | 10.7821 (+36.9%) |
| B | 2.8997 (+33.8%) | 3.2952 (+33.4%) | 10.8748 (+35.7%) |
| C | 2.9165 (+33.0%) | 3.3118 (+32.7%) | 10.8936 (+35.5%) |

- 对角 33.4–35.5%，交叉 32.7–36.9%；换训练 image 最多损失 1.6 个点；
- 结论：不是 checkpoint-specific，是 NPC workload-family specific，与 GCC PGO 一致；
- 同 session 对比 GCC PGO：clang PGO 快 2.6–3.5%。

**可移植性**：v3（AVX2/BMI2）比 generic 快 0.7–2.6%；v2 与 generic 持平但仍保留
30.8–33.9% PGO 收益；`v4` 本机 SIGILL；`native` 比 v3 慢 0.6–0.7%。v3 是 ISA 基线，不是 native。

**最终两个 release 配置**：

```sh
# plain（默认，无 profile）
clang++ -O3 -std=c++17 -flto ...          # 3.7841 / 4.2979 / 14.7409 s
# PGO（备选）
clang++ ... -fprofile-instr-generate ...  # 训练 200k
clang++ ... -march=x86-64-v3 -fprofile-instr-use ...  # 2.889 / 3.262 / 10.782 s
```

占 GSIM 比例：plain **72.6–74.7%**；PGO **96.4–99.3%**。
对 Verilator-clang：plain 2.56–2.62x，PGO 3.37–3.53x。
产品模型源码仍为 `da14bec0…`，无代码改动。分支 `p8 7ac8b39`。

### 8.32 P9：小组+每组函数判定，负结果（2026-12-06）

P9 回答“GSIM 式小组 + 每组函数能否救回 plain”。

**g192 每组函数对照**（`--group-func`，默认 off，输出与 P7 默认逐字节一致）：

| 形态 | prefix | full | `.text` | 编译 user |
|---|---:|---:|---:|---:|
| off（P7 默认） | 0.5448 | 3.9445 | 1,071,733 | 13.52 s |
| inline | 0.5467 | — | 1,130,885 | 10.97 s |
| noinline | 0.5463 | 3.9712 | 1,129,117 | 11.38 s |

- g192 上每组函数基本中性（full 0.9933–0.9959），`.text` +5.4%，编译 CPU -16%。

**小组扫描（每组函数，200k prefix，3 轮）**：

| cap | groups | C | A | G active | `.text` | prefix | vs g192 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| g192 inline | 795 | 24,553 | 21,549 | 136.5 | 1,071,733 | 0.5475 | 1.0000 |
| g192 fn | 795 | 24,553 | 21,549 | 136.5 | 1,129,117 | 0.5532 | 0.9895 |
| g128 fn | 1,217 | 25,951 | 18,813 | 181.4 | 1,195,469 | 0.5641 | 0.9704 |
| g96 fn | 1,670 | 26,697 | 17,771 | 228.1 | 1,244,697 | 0.5916 | 0.9254 |
| g64 fn | 2,498 | 28,291 | 14,873 | 290.5 | 1,343,205 | 0.6334 | 0.8643 |
| g48 fn | 3,967 | 28,933 | 13,624 | 397.5 | 1,473,333 | 0.7954 | 0.6883 |

完整 NPC：g192 inline 3.9244；g192 noinline 0.9959；g96 inline 0.9318；g64 inline 0.8996。

判定：

- **H2 拒绝**：每组函数没有让任何小组变快；小组全内联 `.text` 也更大（g64 1.202 MB vs g192 1.072 MB），所以不是“内联导致膨胀”。
- **H1 确认**：g48 的 A 降 36.8%，但 active groups 涨 2.9x，每组平均只执行 34.3 ops（g192 是 157.9）；每 group 固定开销超过省下的 op。
- 当前 **g192 fused+inline 是本 IR 的最优形态**；继续追 GSIM 粒度必须改 per-node 执行模型，而不是 codegen 函数边界。

**Release 最终 gate（P5，master `3a1f501`，5 轮）**：

| image | config | median | vs V-GCC | vs V-clang | vs GSIM |
|---|---|---:|---:|---:|---:|
| microbench | plain LTO | 3.8888 | 3.288x | 2.577x | 0.742x |
| microbench | clang PGO+v3 | 2.9266 | 4.369x | 3.424x | 0.986x |
| variant 4x | plain LTO | 4.4294 | 3.226x | 2.526x | 0.721x |
| variant 4x | clang PGO+v3 | 3.3462 | 4.270x | 3.344x | 0.955x |
| CoreMark 5 | plain LTO | 14.6358 | 3.350x | 2.629x | 0.738x |
| CoreMark 5 | clang PGO+v3 | 10.9538 | 4.476x | 3.513x | 0.986x |

PGO vs plain LTO：24.5–25.2%；同 host LTO vs 冻结 clang `-O3` +1.71%；
clang PGO+v3 vs GCC PGO +3.61%。分支 `p9 d3b0198`、`master 3a1f501`。

### 8.33 P12/P16：执行层与 RepCut 均负（2026-12-06）

**P12 执行层测量**：

- mux arm 已经是惰性（`c ? a : b`），34,035 个站点实测每个只求值 1.000 个 arm；
- 真正的浪费是“被物化的 arm-only 节点”：1,177 个、3,661 ops/step = A 的 18.6%；
- 当时据 P10 边际系数估计 op evaluation 只占 ~13%；**P18 更正**：该系数不是时间占比，表达式指令实测占 57.4%（见 8.42）；
- support ≤6 的 LUT 只覆盖 0.35% 静态 op；SWAR 需要改存储布局（P8-D 已 -20.4%）；
- lazy-arm 原型：prefix +1.1%，full -0.4%，flto 下 0.0% -> 不保留。
- 结论：**执行层减 op 没有空间；瓶颈在字段/激活/控制流/缓存**。

**P16 RepCut 可行性**：

| P | 最优分区 | 复制因子 R 静态 | 最忙 slice ops/拍 | 工作上限 | 1 屏障预估 |
|---:|---|---:|---:|---:|---:|
| 1 | — | 0 | 21,410 | 1.00x | 1.00 |
| 2 | exact-union | 0.005 | 17,264 | 1.25x | **1.19** |
| 4 | exact-union | 0.214 | 14,671 | 1.47x | **1.28** |
| 8 | exact-union | 0.439 | 12,738 | 1.69x | **1.32** |

- 复制很便宜（远低于 3x 门），RepCut 确实消掉了现行 MT 的 59.8% 跨 slice 成本；
- 但 **NPC 的并行性在时间上（波前），不在空间上**：P=2 最忙 slice 占 90–94%，
  P=4/8 仍占 80%/68%/59%；理想动态划分 P=4 可达 2.9x，静态只有 1.28x；
- 论文原版 full-cycle RepCut（放弃 activity）是 0.33/0.53/0.89x，需要 16–24 线程才回本；
- P=2 上限 1.19x（零串行、98ns 屏障），低于 1.2x 门 -> **no-go，不做原型**。

结论：NPC 的 MT 失败不是同步实现问题，是**活动波前**的结构性质；
32-bank 合成设计（活动均匀、可静态划分）仍有 T=4 2.85x、T=8 4.02x。
分支 `p12 636998c`、`p16 49e7f65`。

### 8.34 P13/P15：前端差分与 v2 设计（2026-12-06）

**P13 前端差分 census**（同一 NPC，GSIM FIRRTL 图 vs Verilator AST vs EIR）：

| 阶段 | data ops |
|---|---:|
| GSIM TopoSort（raw FIRRTL） | 92,268 |
| Verilator AST（提取前） | 102,554（+11.1%） |
| 我们 DCE 后（EIR 输入） | **92,418（+0.2%）** |
| EIR（融合后） | 126,536（+36.9%） |
| GSIM Final（优化后） | 43,715 |

- **前端失真不是主因**：DCE 后只差 +0.2%；
- EIR 的 +36.9% 来自 fusion 重复：34,118 extra，81.3% 是重复的 mux+eq；
- op 结构：`eq` 2.21x、`extend` 24.2x、`slice` 0.39x、`mux+when` 1.39x；
- 97.8% 的 eq 是跟常量比，64.1% 的 mux 选择条件是 `eq(x,const)`（case lowering）；
- 我们的优化删 41.3%，GSIM 删 52.6%；
- 规范化上界：扩展折叠 -9.8% op、case/one-hot -21.9% op 流量；`_GEN_` 合并无效。

**P15 v2 设计**（`V2-DESIGN.md`）：推荐 **V2-D**——保留 g192 粗组，去掉组合活动位（ungated），
寄存器双缓冲，只给 fwrite/display 留 sink 门控，叠加 case 链折叠、扩展折叠、lazy-arm。

- 依据：g192 下活动位只省约 12% tree op，却要付 1,083 次 field compare、1,770 次 activation OR、
  100 word check、~25% `.text`；P1 的 per-node 门控镜像实验 +80.7% wall；
- 预期：median plain 3.25 s（87% GSIM）、PGO 2.55 s（111% GSIM）；
  plain ≤3.0 概率 25%，PGO ≤2.5 概率 45%；
- 发现 E3 `gen/eir/opt.py` 的 re-cut 会丢仍有读者的表达式（F 126k→47k 不合法，
  200k banner 第 71 字节 `*`→`X`）；生产路径不经它，但 M1 必须先修并补等价测试；
- M1（规范化）-> G1（F -10%、prefix +2%）-> M2（ungated，prefix +8% 硬门槛）。

**并行进行的其他线**：P10b autotune（17/18）、P11 BOLT（19/20，已装 llvm-bolt 23.1.5）、
P14 规范化 pass（23）、P17 第二真实设计移植（15/16，XiangShan mini-chisel6 或 HammerBlade）。

### 8.35 P15：v2 规范化 G1 失败，ungated 结构不可行（2026-12-06）

**先纠正 87.8%**：上一版写的是 `A / cut_edges = 21,549 / 24,553`，纯数值巧合。正确口径：

| 量 | 公式 | 值 |
|---|---|---:|
| prefix | 19,319.9 / 126,536 | **15.27%** |
| full | 21,549.8 / 126,536 | **17.03%** |

即 gating 跳过 83–85% 的静态 tree op；ungated 会执行 5.87x（full）/ 6.55x（prefix）。
`V2-DESIGN.md` 已加勘误并删除 V2-D。

GSIM `SuperNodeMaxSize=35` 是 **node 数**（`graphPartition.cpp:95` 比较 `member.size()`），
post-opt 约 238 ENodes/unit；无论阶段，GSIM 的 gating 单元都比 g192（~160 op）粗。

**E3 修复**：`_new_comb` 用 `len(nodes)` 分配 id，CSE/DCE 删点后与存活 id 冲突，
导致 extraction 指向错误节点。改为 `max(id)+1`；新增 `test_new_comb_avoids_id_collision`
与 `tests/v2_equiv.py`（17 fixtures flatten+interp 全 PASS）。
修复后 E3 真实效果只有 F −3.8%，之前 F=47k 是冲突损坏。

**M1：ext-fold + case switch**（171 条 L≥8 case 链 -> switch，7,520 op -> 171）：

| G1 项 | 要求 | 结果 | 判定 |
|---|---|---|---|
| 200k / full 正确性 | bit-identical | `1d40202d…` / `0a299bbf…` | PASS |
| fixtures | 13/13 | 14/14 | PASS |
| F | −≥10% | 126,536 -> 108,757（−14.05%） | PASS |
| **prefix wall** | **≥+2%** | **0.980x** | **FAIL** |

- fields 5,201->4,861、groups 795->683、words 100->86、`.text` −5.66%、A −8.63%；
- wall：ext-fold only 0.986x、case switch only 0.991x、both 0.980x（full 0.999x）；
- 省掉的 zext 本来就被 clang 折叠；switch 的间接跳转抵消了比较/选择收益。

**ungated 下界探针**：

```text
200k：ref 0.566 s -> act-all 2.423 s（4.28x 慢）
```

即使把 field 开销全省掉也回不到 +8%，G2 结构上不可达；M2 未开写。

**结论**：v2 规范化 + ungated 这条线到 G1 为止，不再继续；v1 默认不动。
唯一保留 E3 id 冲突修复（独立正确性修复，需单独评审）。
现在确定：**wall 由每步固定成本/代码布局主导，不是 tree op 数**；
下一步应分解固定成本（P18：word check/chunk call/field/commit/cache/branch），而不是继续减 IR op。

### 8.36 P11：BOLT 后链接优化，plain 3.040 s（2026-12-06）

BOLT 是这一轮最大的构建侧收益：**plain LTO 3.866 -> 3.040 s（1.270x）**。

| build | wall（5 轮） | 加速 | `.text` | RSS |
|---|---:|---:|---:|---:|
| plain clang `-O3 -flto` | 3.866 s | 1.000x | 1,004,785 B | 136,012 KiB |
| **plain + BOLT** | **3.040 s** | **1.270x** | 622,640 hot + 404,343 cold | 136,048 KiB |

- 训练：15 次完整 microbench，50 kHz，3.19M samples，约 75 s；
- 200k prefix 训练（511k samples）反而慢 2.6%，不采用；
- 收益主要来自 `-reorder-blocks=ext-tsp`（单独 1.269x），split 再加一点；
  函数重排/ICF/alignment 均为噪声。

跨 image（训练 image 几乎不影响）：

| test | micro-trained | variant-trained |
|---|---:|---:|
| microbench | 1.269x | 1.261x |
| variant 4x | 1.266x | 1.259x |
| CoreMark5 | **1.283x** | 1.263x |

三个 image 的 UART/halt/cycle 全部一致。

**PGO + BOLT 为负**：PGO+v3 2.992 -> 3.303 s（0.890x）；只做 block reorder / blocks+split /
blocks+hfsort 也全部 0.88–0.90x。full-run PGO 控制实验（1.007x）后 BOLT 仍 0.893x。
结论：**PGO 构建不要接 BOLT**。

其他后链接手段（lld、`--icf=all`、`--sort-section=name`、BOLT `-icf=1`、
`-align-functions=64`）全部 ±0.2%，不保留。

工具链：BOLT instrument 模式在本机因 JITLink GOT bug 不可用；改用 root `perf record`
（50 kHz）+ `perf2bolt -ba --strict=0`。样本密度决定效果：15k→1.04x、210k→1.19x、3.19M→1.27x。

Release：`release/build.sh --bolt` 已实现并端到端验证（3.075 s vs 3.960 s = 1.281x，golden），
opt-in，默认路径不变；支持 `BOLT_DATA` 复用、`BOLT_RUNS/BOLT_FREQ/BOLT_CPU`。
分支 `p11 2c696a4/f038679`，已合入 master `f038679`。

供参考（P14b 之前的历史数字）：plain+BOLT 3.040 s 是 GSIM 的 **93.0%**；PGO 2.927 s 是 96.6%，且 PGO+BOLT 不叠加。最终 g128 的 BOLT/PGO 见 8.41。

### 8.37 P10：autotune 与 BOLT 不叠加，判定 negative（2026-12-06）

**flock 死锁修复**：`ab_full()` 持有 `bench.lock`，旧路径在外层又包了一次；
flock 按 open file description 计，同进程第二个 fd 再取同一文件会永久阻塞。
现在：`HELD` 检测重入、`SIGALRM` 600 s 上限、进程级 `autotune.lock` + `pgrep` 单实例；
文档写明**禁止外层再套 flock**。

**autotune vs BOLT**：

| primary image | wall | vs plain |
|---|---:|---:|
| plain LTO g192 | 3.961 s | 1.000x |
| plain LTO + BOLT g192 | 3.156 s | **1.259x** |
| plain LTO + BOLT + chunk2 | 3.166 s | 1.256x |

- chunk2 在 plain LTO 上 +0.88%（15 轮），但 confirm 后 <1%；
- 在 BOLT 上只剩 +0.42% / +0.38%，低于门限、落在噪声内；
- 两者优化同一批 settle 热块，收益被 BOLT 吸收；
- BOLT profile 与布局绑定：g192 profile 套到 chunk2 二进制上 **0.784x（慢 22%）**，
  所以 profile 不能跨参数集复用；release 会重新采样；
- `release/build.sh` 拒绝 `--autotune --bolt` 同时使用；默认路径不变。

**模型与命中率**：holdout 误差 mean 2.3%、max 3.8%；最终 LTO 候选 top-1 **0/2**、
top-2 **0/2**——模型只适合把 210 点池缩到 6–10 个候选，最终仍靠完整 A/B。

最终 wall：primary plain LTO ~3.99 s -> autotune 3.98 s（1.0088x）；
variant 1.0015x（25 轮 1.0043x）。两 image 不回归，但无人达到 1%，判定 **negative**，
默认保持 g192。`AUTOTUNE.md`、`release/build.sh --autotune`（opt-in）保留。

内存：峰值 RSS 541 MB（perf2bolt）/ 144 MB（npc）/ 135 MB（llvm-bolt）；
最低 MemAvailable 8 GB；perf.data/fdata 用完即删。master `5e76080`。

### 8.38 P14：casefold +7.89%，plain 有望到 2.9 s（2026-12-06）

P13 指出的 case 链是真正的大头：3,906 条 MULGPC `casez` 恒等 mux 链
（23,436 个 eq/mux）被消除，DCE 再删 3,931 个 case wire。

| 项 | v1 ops | EIR F | EIR M | groups | `.text` | wall |
|---|---:|---:|---:|---:|---:|---:|
| 基线 N1 | 98,475 | 126,536 | 9,324 | 795 | 1,004,785 | 1.000 |
| **P14-B `casefold`** | **74,809** | **79,531** | **9,208** | **525** | **906,337** | **+7.89%** |
| P14-A `extfold` 单独 | 86,334 | 114,450 | 9,296 | 723 | 991,967 | 0.998 |
| A+B | 62,701 | 78,743 | 6,943 | 507 | 959,295 | 0.958 vs B |
| 谓词提取为字段 | - | 76,788 | 10,179 | 531 | 960,337 | 0.914 vs B |

- full NPC **+7.89%**、200k prefix +4.34%、CoreMark5 **+6.15%**；
  同二进制对照 1.0007x（0.994–1.013），收益真实；
- F −37.1%、groups −34.0%、extra inline −68.4%；
- raw → 优化后 163,621 -> 74,809 = **−54.3%**，已超过 GSIM 的 −52.6%；
- extfold 单独中性，与 casefold 合用反而慢 4.2%（去掉的 cast 是物化边界）；
  谓词提取慢 8.6%；P14-C 在 B2 后无候选。

**组合投影（当时估计，最终见 8.40/8.41）**：

```text
plain LTO 3.96 / 1.0789 ≈ 3.65 s
plain LTO + BOLT ≈ 3.65 / 1.26 ≈ 2.90 s   （GSIM 2.827 的 97.5%）
PGO+v3 / 1.0789 ≈ 2.71 s                  （可能超过 GSIM 4%）
```

注意 BOLT profile 必须对新二进制重新采样（P10 已证明 profile 跨参数集复用会慢 22%）。

P14 当前仍是 opt-in；已要求把 casefold 设为默认、重新冻结 IR/EIR/groups，
并跑 plain/BOLT/PGO 三组组合 gate。分支 `p14 f7033ec`。

### 8.39 P19：设计套件 MT 矩阵，边界量化（2026-12-06）

用 6 类合成设计测 MT（100k cycles，3 轮中位，T=4 为门限列）：

| 设计 | T=1 | T=2 | **T=4** | T=8 | 跨 field/pair | 跨活动 | busy4 |
|---|---:|---:|---:|---:|---:|---:|---:|
| A 32 bank | 0.776 | 1.75x | **2.78x** | 3.02x | 0 | 0% | 0.250 |
| B 冷配置 | 0.403 | 1.62x | **2.20x** | 2.25x | 8/48 | 0.10% | 0.254 |
| Brc RepCut | 0.404 | 1.57x | 2.18x | 2.23x | 0 | 0.10% | 0.251 |
| C 流水线 | 0.409 | 0.87x | **0.69x** | 0.45x | 3/3 | 100% | 0.250 |
| D 松耦合 | 0.405 | 1.63x | **2.23x** | 1.25x | 1/3 | 10% | 0.259 |
| Drc RepCut | 0.407 | 1.65x | 2.30x | 1.29x | 0/0 | 10% | 0.257 |
| F 突发波前 | 0.379 | 1.09x | **1.21x** | 1.08x | 0 | 0% | 0.299 |

全部 T=1/2/4/8 bit-identical。

结论：

- **MT 有效（≥1.5x）**：A/B/D 类——bank 型、冷 cut、粗独立单元；
- **MT 无效**：C（cut 每拍活跃，1 个 field 就 0.87x）、F（突发活动 + 640 groups/192 regs，
  固定开销 2.19 µs/cycle）；
- T=4 barrier 底噪约 0.8 µs：1.5x 需 T=1 ≥1.85 µs/cycle，2x 需 ≥3.1 µs；
- 拆分顺序单元比加 slice 更糟：D 2.23x(T=4) -> 1.25x(T=8)；
- RepCut：B 中性（冷边本来不花钱），D 小幅 +3%（2.23 -> 2.30x）；
  C 需要 4.5x 复制因子，超过 3x 门限；
- NPC 0.78x 是三件事叠加：live cut、状态/组数大、活动突发。

资源：峰值 RSS 168 MB，最低 available 7.7 GB。分支 `p19 35bf421`。

### 8.40 P14 g192 组合 gate（历史）：PGO+casefold 首次超过 GSIM（2026-12-06）

本节是 P14 g192 的历史 gate；最终默认已改为 g128，结果见 8.41。两次 GSIM 中位不同
（2.872 vs 2.8286）是不同 session 的波动，比较以各自同场区间为准。

casefold 默认化后的三组配置，在两个 image 上与 GSIM 交错测量（全部 good trap、同 cycles）：

| image | 配置 | 轮数 | 中位 wall | 区间 | vs GSIM |
|---|---|---:|---:|---|---:|
| primary | GSIM | 5 | 2.872 s | 2.831–2.901 | 1.000x |
| primary | plain + casefold | 5 | 3.661 s | 3.599–3.684 | 0.785x |
| primary | + BOLT | 5 | 2.875 s | 2.817–2.893 | 0.999x |
| primary | **PGO + casefold** | 5 | **2.780 s** | **2.754–2.809** | **1.033x** |
| coremark5 | GSIM | 3 | 10.884 s | 10.805–10.924 | 1.000x |
| coremark5 | plain + casefold | 3 | 13.959 s | 13.772–14.048 | 0.780x |
| coremark5 | + BOLT | 3 | 10.860 s | 10.800–10.940 | 1.002x |
| coremark5 | **PGO + casefold** | 3 | **10.480 s** | **10.412–10.515** | **1.039x** |

- PGO 两个 image 的区间都不与 GSIM 重叠：primary 最慢 2.809 < GSIM 最快 2.831；
  coremark5 最慢 10.515 < GSIM 最快 10.805；
- 对历史最好 GSIM 2.827 s，PGO 2.780 s 仍快 1.7%；
- PGO profile 按 release 默认用 microbench 200k 训练，coremark5 属于跨 image，
  仍快 3.9%——比同 workload 训练更有说服力；
- BOLT 与 GSIM 打平（primary 0.999x、coremark5 1.002x）；plain 仍差 22%，
  所以在本节（g192）时“无 PGO 口径”尚未超过——P14b g128 已把 BOLT 推到 1.022x；
- 第三个 image（variant 4x）：PGO 3.157 s vs GSIM 3.210 s（1.017x）、
  BOLT 3.263 s（0.984x）、plain 4.175 s（0.769x），3 轮区间不重叠；
- 对 Verilator：PGO primary 4.62x（GCC）/ 3.61x（clang），
  coremark5 约 4.72x / 3.69x。

casefold 本身：F 126,536 -> 79,531（−37.1%）、groups 795 -> 525（−34.0%）、
`.text` 1,004,785 -> 906,337，完整 NPC +7.89%、CoreMark5 +6.15%。
当时以此合入 master（`e3f6540`），`RELEASE.md` 以 PGO g192 为最佳；后被 P14b g128 取代（`795c6b7`）。

### 8.41 P14b 参数重扫：g128 + chunk4 再拿 2.2%（2026-12-06）

casefold 把模型从 795 组压到 525 组后，旧的 g192/chunk4 不再是甜点。
在 casefold 默认模型上重扫 6 cap × 3 chunk × 2 activation：

| 对比 | 轮数 | 基准 wall | 候选 wall | 加速 |
|---|---:|---:|---:|---:|
| 200k prefix（clean paired） | 4 | 0.5418 s | 0.5274 s | **1.0275**（min 1.0194） |
| full NPC，plain LTO | 5 | 3.5957 s | 3.5140 s | **1.0233**（min 1.0204） |
| full NPC，PGO 重训 | 5 | 2.7541 s | **2.7003 s** | **1.0222**（min 1.0121） |

新默认：**g128 / settle-chunk 4 / maskor**（761 groups、25,034 cut edges、
`.text` 950,743）。参数 A/B 的 PGO 是 2.7003 s（同 session 2.7541 -> 2.7003），
最终同场 gate 进一步测到 **2.6588 s**（见下表）。同二进制 PGO control 1.0014x，
排除 harness bias。

负结果：

- branch 激活全面慢 8–15%，未进 full；
- cap 224/256 慢 4–7%（组太大，maskor 激活放大）；
- g128-c8 在 plain 下 1.0252，但 PGO 重训后只剩 1.0035；
- g128-c2 PGO 1.0134；只有 g128-c4 在 plain 与 PGO 都稳定 ≥1%。

正确性：prefix/full/PGO 全部 UART golden；PGO g128 在 primary、variant 4x、
CoreMark5 三图 UART 逐字节一致，halt PC/code、cycles 匹配。

发布状态：`release/build.sh` 默认改为 `npc.groups.g128.json` + `--cap 128`；
P14B-REPORT、release 文档已更新。g128 组文件曾被 `.gitignore` 忽略，已补提交
（否则新 clone 无法按默认构建）。`p14b` 已合 master `a9a0ab7`。

**最终同场 gate（5 轮 primary / 3 轮另两图，全部 bit-identical）**：

| image | 配置 | wall 中位 | 区间 | vs GSIM |
|---|---|---:|---|---:|
| primary | GSIM | 2.8286 s | 2.7980–2.8617 | 1.000x |
| primary | plain g128 | 3.4900 s | 3.4479–3.5004 | 0.811x |
| primary | BOLT g128 | 2.7682 s | 2.7550–2.7723 | **1.022x** |
| primary | **PGO g128** | **2.6588 s** | **2.6293–2.6867** | **1.064x** |
| variant 4x | GSIM | 3.1733 s | 3.1705–3.1845 | 1.000x |
| variant 4x | BOLT g128 | 3.1748 s | 3.1725–3.1821 | 1.000x（平手） |
| variant 4x | **PGO g128** | **3.0538 s** | **3.0250–3.0613** | **1.039x** |
| CoreMark5 | GSIM | 10.6945 s | 10.6707–10.7712 | 1.000x |
| CoreMark5 | BOLT g128 | 10.5145 s | 10.5128–10.5472 | **1.017x** |
| CoreMark5 | **PGO g128** | **10.0053 s** | **9.9745–10.0577** | **1.069x** |

同场确认：PGO g128 比 GSIM 少 **6.0% wall（1.064x 吞吐）**，区间不重叠；
BOLT g128 在 primary/CoreMark5 也超过 GSIM（1.022x / 1.017x），variant 平手。
本节 plain 的 3.514 s（参数 A/B）与 gate 表的 3.490 s 相差 0.7%，是 session/构建差异；
以 gate 表为准。
BOLT 在 g128 新二进制上重采 profile（15 runs / 50 kHz、2.80M samples），
`ext-tsp + hfsort + split-all-cold`，profile 用完即删。
### 8.42 P18 固定成本分解：issue/fetch-bound，布局是唯一 ≥5% 杠杆（2026-12-06）

P18 先纠正了一个前提：**“op 求值只占 13% step 时间”是把 P10 成本模型的
`c_op` 边际回归系数误当成时间占比**。13% 意味着每核心周期约 17 个 IR op，
而实测峰值只有 5–6 IPC，不可能成立。

本机无硬件 PMU（`perf stat` cycles/instructions 不支持，APERF/MPERF 为 0），
改用 TSC + cachegrind + `perf record -e cpu-clock` 交叉验证：

| 指标 | 每步 |
|---|---:|
| TSC cycles | 7,790 |
| 退休指令 | 27,244 |
| 其中表达式行 | **57.4%** |
| 分支 / 误预测 | 2,133 / 234（11.0%） |
| L1i miss | 2,642（9.4–9.7%） |
| 每步取指 | 165 KB（L1i 仅 48 KB） |
| commit 占比 | 3.08%（perf）/ 3.21%（TSC 探针） |

拟合式（RMSE 0.8%）：

```text
TSC cycles = 0.113*Ir + 2.73*L1i_miss + 3.51*branch_mispredicts
```

结论：

- 每步是 **issue + fetch bound**，不是字段/激活记账 bound；
  48 KB L1i 对 165 KB/步的代码流，解释了为什么 IPC 只有 1.9（按核心频率）；
- 唯一 ≥5% 的实测杠杆是**代码布局**：BOLT 1.245x full / 1.250x prefix
  （4.083 -> 3.279 s，UART golden），L1i miss 降 25%，独立复现 P11；
- 结构性消融全部 <2% 或负：chunk merge +0.1%、activation batching +1.1%、
  activity width <2%、heat reorder −3.1%、direct commit scan −11.5%；
- 因此不再改 codegen，发布配置继续走 BOLT/PGO 布局杠杆。

这也解释了 casefold 为什么有效：它删掉 37% 的表达式代码，直接降低取指压力；
而 P12 的 LUT/SWAR/lazy-arm 只动少量 op，所以不转化为 wall。

提交：`66d063c`、`87448e0`（分支 `p18`，未合 master）。

### 8.43 P17 第二真实设计：M2 通过，XiangShan bit-identical（2026-12-06）

XiangShan mini-chisel6（RTLMeter `designs/XiangShan` rev `8fae59b`）：
865,916 行 `SimTop.v`、999 模块；UART 为 `difftest_uart_out_valid/ch`。

| 阶段 | 结果 |
|---|---|
| M1 提取 | 221,732 vars / 1,053,682 ops / 77,516 regs / 402 mems；31.7 s，峰值 RSS 8.96 GB |
| unsupported | 原始 52（0.005%）；修正后剩 1,872 个 `STMTEXPR`（`xs_assert` 等纯副作用） |
| EIR | F 1,090,571 / M 165,706；g192 8,276 groups；codegen 10 s |
| model | 86.7 MB；clang `-O1` 9m45s、5.5 GB RSS；需 `-fbracket-depth=20000`、512 MiB 栈 |

**M2 正确性：通过（bit-identical）**

| | Verilator | EIR `-O1` |
|---|---:|---:|
| 200k prefix UART | 34 B | **34 B** |
| full 293,571 cycles UART | 404 B | **404 B** |
| UART FNV / sha256 | b83d75b4… / 6ce758b0… | **相同** |
| 首个 UART valid | cycle 4023 | **cycle 4023** |
| 退休指令 / cycles | 正常 | **正常 / 293,571** |
| wall | 83.6 s | 455.1 s |
| cycles/s | 3,513 | 645 |
| RSS | 20 MB | 1.07 GB |

`cmp out/xs-full.uart out/xs-ref-full.uart` 通过，结尾 `CoreMark Iterations/Sec 433`。

**根因：0x10000000 的 DPI-C 启动 flash**

- 启动路径是 `flash_read(addr, out)`（带输出参数的 DPI task），不是 `ram_read`；
- extractor 只支持 `ram_read/write`，把该 task 丢掉，`helper.r_data` 无驱动、读回 0；
- 核心在 0x10000000 取到 0，跑飞到 0x40/0x80，永远不退休——所以之前看到
  “复位释放、FTB s1 有 0x10000000，但 f0/f1 fire 全 0”；
- 修复：`--ext-flash-depth N` 把 `flash_read(addr,out)` 映射为
  `mem_read(__ext_flash, addr>>3)`，`out` 记为 clocked dly 目标；
  harness 预载两条 64-bit 启动字（`addiw/slli/jr` -> 0x80000000）。

此前还补了 Chisel 掩码 SRAM 写：402/402 memory 可写、760 条 masked write；
`tests/p17/loop_mem.sv` 是最小复现；NPC release `model.cpp` 仍为 `da14bec0…`。

静态审计确认：14 个 probe 信号都只在一个 always 块内赋值，没有 `dly_block`
丢 reset；`s0_pc_reg_dup_0` 被 union-find 合并到 PPM 端口，IR 中以
`bpu.s0_pc_dup_0_ppm.stallPC_src` 存在。之前“0–2100 拍无 fire”是正常的
BPU/TAGE SRAM 上电复位，参考同样静默到 2101 拍。

**性能（容量数据，不是竞争力结论）**：

```text
EIR -O1 full：455.1 s、1.07 GB RSS、645 cycles/s
Verilator：83.6 s、3,513 cycles/s
-> 慢 5.45x
```

**M3 决定停止**：香山体量太大（1.05M ops、86.7 MB 单 TU、8.96 GB 提取峰值），
`-O3` 编译超过 11 分钟仍未完成，用户决定不再追 M3，避免继续占用内存/时间。
M2 的 bit-identical 结果完整保留；分支 `p17` 收尾 commit `9f58f49`，未合 master。
下一步改用更小的 Rocket 类设计。

**结论**：

- EIR 现在在**第二个真实设计**上 bit-identical：1.05M ops、8,276 groups、404 B UART；
- 正确性门槛（M2）通过，跨设计不再只是“能提取/能编译”；
- 性能仍差 5.45x（-O1），M3 因容量压力停止；1M ops 单 TU 已到当前 codegen 的实用边界；
- 分支 `p17`，commit `cd6f918`，已 push，**未合 master**。

**已停止**：M3 不再追；1M ops 记为当前 codegen 的容量边界。下一步换小设计。

### 8.44 P21 Rocket 三方对比：EIR 慢于 Verilator，且模型不正确（2026-12-06）

用 GSIM 自带的 Rocket ready-to-run 设计，同一份 RTL、同一个
`microbench-rocket.bin`、同样 2,000,000 cycles：

| 配置 | sim 时间 | kc/s | wall（含启动） | RSS |
|---|---:|---:|---:|---:|
| Verilator -O1 | 17.453 s | 114.6 | 18.340 s | 281 MiB |
| Verilator -O3 | 17.621 s | 113.5 | 18.601 s | 284 MiB |
| **GSIM -O1** | **2.273 s** | **879.9** | 5.526 s | 88 MiB |
| **GSIM -O3** | **2.235 s** | **894.9** | 5.495 s | 88 MiB |

12 次计时运行全部完整跑完 2M cycles；MicroBench PASS，设计输出
sha256 `59eafda…` 一致，最终 256 MiB 内存 hash `6b13ad04…` 一致。
`io_success` 在该 RTL 里硬接 0，不能作为完成信号。

**EIR 提取/建模成功**：

| 项 | 数值 |
|---|---:|
| 提取 | 3.47 s / 289 MiB；80,238 ops、14,722 vars、2,705 regs、93 mems |
| EIR | F=86,487、M=20,838；g128 967 groups |
| model.cpp | 6.9 MB；`-O1` 编译 13.5 s / 409 MiB |
| 运行 | **36.467 s、54.8 kc/s、280 MiB** |

**但模型不正确**：

```text
寄存器在变化，模型没有冻结
256 MiB 内存数组从不被写
最终 mem_hash 3dc332d4…（等于新载入镜像）
Verilator/GSIM 的 golden 是 6b13ad04…
```

最可能原因：主内存写是 masked / partial lvalue SEL，extractor 报
`partial lvalue SEL` 后把写丢掉；`fwrite` 也被丢掉，所以 UART 输出不可见。
async-reset 两个块同样被 tolerate，work-dir 里临时注释 abort 才能跑。

**性能对比（必须连口径一起看）**：

```text
按 wall（含模型构建/启动）：
  EIR 36.467 vs Verilator -O3 18.601  -> 1.96x 慢
  EIR 36.467 vs GSIM -O3     5.495  -> 6.64x 慢
按纯 sim loop：
  EIR 36.467 vs Verilator -O3 17.621  -> 2.07x 慢
  EIR 36.467 vs GSIM -O3     2.235  -> 16.3x 慢
```

EIR 还是在**不做任何内存写**的情况下慢 2 倍；修好 masked write 后只会更慢。
所以 Rocket 线的结论是：

```text
提取/建模：能过（80k ops，远小于香山 1.05M）
正确性：不过（内存写丢失）
性能：慢于 Verilator，更慢于 GSIM
调优：没有意义，先修正确性
```

分支 `p21`，commit `e06a1b7`，已 push，未合 master。
这不是“EIR 在 Rocket 上接近 GSIM”，而是“跨设计性能没有成立”。

---

## 9. 线程数与活动率

### 9.1 10% 活动率

| 线程 | off | both | 加速 |
|---:|---:|---:|---:|
| 1 | 752 ms | 79 ms | 9.5x |
| 2 | 389 ms | 50 ms | 7.8x |
| 4 | 209 ms | 35 ms | 6.0x |
| 8 | 138 ms | 37.8 ms | 3.7x |
| 16 | 95.5 ms | 44.2 ms | 2.2x |

### 9.2 50% 活动率（修正后）

| 线程 | off | both | 加速 |
|---:|---:|---:|---:|
| 4 | 213.4 ms | 118.1 ms | 1.81x |
| 8 | — | 83.0 ms | — |
| 16 | 176.4 ms | 81.4 ms | 2.17x |

### 9.3 解释

- 10% 活动率：both8 最优（35.2ms），16 线程反而慢（48.4ms），因为剩余计算太少、同步占比高；
- 50% 活动率：both16 最优（81.4ms），略好于 both8（83.0ms），远好于 both4（118.1ms）；
- 因此“线程数最优值”取决于活动率，不存在一个固定答案；
- 低活动率需要用 dispatch 剪枝（见同步分析 P1）来避免空唤醒；
- `--prof-exec`：both8（10%）thread utilization 22.3%，waiting 59.7%，mtasks 126；off8 utilization 51.3%。

### 9.4 数据修正记录

- 早先 bench50 的 both16 构建（`fix_both16`）生成代码中**没有 `VactRegGen` 插桩**，实际等价于 off 构建，因此得到“16 线程收益归零”的错误结论。
- 重新构建（`re16`）后 stats 显示 `Activity, NBA supernodes 35`、`Generation registers 35`，插桩正常；测得 both16 = 81.4ms。
- 验证插桩是否生效的方法：`--stats` 后检查 `Activity, NBA supernodes` / `Activity, Generation registers`，或 grep 生成代码中的 `VactRegGen`。

---

## 10. 当前结论（EIR 后端，2026-12-06）

最终发布（master `795c6b7`，P14b g128；NPC microbench 1,510,403 cycles）：

| 配置 | microbench | vs GSIM | variant 4x | vs GSIM | CoreMark5 | vs GSIM |
|---|---:|---:|---:|---:|---:|---:|
| Verilator 默认 GCC | 12.57 s | 0.225x | 14.24 s | 0.223x | 49.41 s | 0.216x |
| Verilator clang 重编 | 9.93 s | 0.285x | 11.16 s | 0.285x | 38.66 s | 0.277x |
| GSIM 1T | 2.8286 s | 1.000x | 3.1733 s | 1.000x | 10.6945 s | 1.000x |
| EIR plain g128 | 3.4900 s | 0.811x | — | — | — | — |
| **EIR BOLT g128** | 2.7682 s | 1.022x | 3.1748 s | 1.000x | 10.5145 s | 1.017x |
| **EIR PGO g128** | **2.6588 s** | **1.064x** | **3.0538 s** | **1.039x** | **10.0053 s** | **1.069x** |

PGO g128 对 GSIM：1.064x / 1.039x / 1.069x，三个 image 区间均不重叠；
primary 为同场 5 轮交错，wall 少 6.0%。plain g128 只在 primary 计时；
variant/CoreMark5 的 plain 构建未参与最终 gate。Verilator 数字来自 P14 gate，
未在 P14b gate 重跑，对 Verilator 的倍数按跨 session 近似处理。BOLT g128 在 primary/CoreMark5 也超过 GSIM
（1.022x / 1.017x），variant 为平手（1.000x）。

**跨设计（P21 Rocket，负结果）**：同一份 Rocket RTL + microbench，2M cycles：

| 配置 | wall | 相对 EIR |
|---|---:|---:|
| Verilator -O3 | 18.601 s | EIR 慢 1.96x |
| GSIM -O3 | 5.495 s | EIR 慢 6.64x |
| EIR | 36.467 s | — |

EIR 模型还不正确（内存写丢失）。所以“NPC 上超过 GSIM”不能外推到 Rocket。

有效杠杆链（从 Stage 0 24.8 s 到 2.66 s）：

```text
EIR 表达式树 + fusion        20.3 -> 5.9 s
maskor branchless 激活       5.9 -> 5.25 s
g192（maskor 后重扫）        5.25 -> 5.02 s
lazy-pre + commit-changed    5.02 -> 4.16 s
clang 23                     4.16 -> 3.89 s
LTO                          3.89 -> 3.78 s
casefold                     3.78 -> 3.66 s
g128 / chunk4                3.66 -> 3.49 s
clang PGO + v3               3.49 -> 2.66 s
```

已实测 no-go：sub-cone、代数缩减、bit-level、reset 慢路径、op-class 成本模型、
小组/每组函数、字段缓存/压缩、布局/大页/预取/热重排、MT 空间划分、RepCut、lazy-arm、LUT、SWAR。
根本原因（P18 实测）：每步 27,244 条指令，表达式行占 57.4%；L1i 2,642 miss/步、
每步取指 165 KB（L1i 48 KB），是 issue/fetch-bound，不是字段/激活记账主导。
A 不是 wall 代理（A -14.5% 时 wall 持平）。

---

## 11. 已知限制与风险

- **语义子集**：只支持 2-state、单时钟、可综合子集；不支持 timing/#delay、DPI、4-state/X、
  class/queue/动态类型、SVA/property、trace/VPI/coverage。不支持的构造在提取期 abort。
- **前端依赖**：EIR 从 Verilator AST/JSON 导出；前端检查（语法/链接/位宽/lint）复用，
  但调度相关 warning（UNOPTFLAT 等）不适用。
- **跨设计性能没有成立**：P17 XiangShan M2 正确但 `-O1` 慢 5.45x；
  P21 Rocket EIR 比 Verilator 慢 1.96x、比 GSIM 慢 6.64x（wall），且模型
  （内存写）不正确。可以说“NPC 上有效”，不能说“跨设计高性能”。
- **MT**：NPC 上 0.78x（空间划分）/ RepCut 上限 1.19x，根因是活动波前；
  可分区设计（32 独立 bank）T=4 2.85x、T=8 4.02x。MT 仅 opt-in。
- **PGO**：最终 g128 同场比 GSIM 快 6.4%，但 profile 仍绑定该 NPC/workload family；
  跨 image 训练可用（CoreMark5 1.069x），不等于任意设计都成立。
- **构建**：`-march=x86-64-v3` 为 AVX2 基线（host-specific）；v4 本机 SIGILL；
  BOLT 已测：g128 2.7682 s（1.022x GSIM），profile 与二进制参数集绑定，PGO+BOLT 不叠加。
- **E3 `gen/eir/opt.py`**：re-cut 会丢表达式，当前生产路径不使用；v2 必须先修。
- **性能归因**：表达式指令占每步 57.4%，受 issue/L1i/分支限制；只有减少热路径取指才转化为 wall（casefold +7.9%），单纯减 A 收益很低。

---

## 12. 同步开销分析结论

报告：`/home/abc/gsim-probe/SYNC-ANALYSIS.md`

核心数据：

- 零活动基准的每 eval 固定同步成本：1/2/4/8/16 线程约 **150 / 550 / 800 / 1250 / 2050 ns**；
- 来源：每拍对每个 worker 无条件 `addTask` + 主线程 `waitDone`；
- 10% 基准里约 90% 的 eval 完全空闲，但仍付满额同步；
- 8 线程 1.75 µs/eval 中，关键路径真正执行代码只有约 0.1–0.2 µs，**≥80% 是 handoff/同步**；
- 门控比较只占 <5%。

经验模型（非理论公式，拟合误差约 12%）：

```text
T(p,n) ≈ (1-p)·S(n) + p·W(n)
```

优化方向（按性价比）：

1. **P1：dispatch 前按活动位剪枝**，空闲 eval 在调用线程复用串行路径；预计 10% 基准 8T 35→18ms、16T 44→14ms；
2. **P4：消费端私有 `seen` + 按 owner 布局**；
3. **P3：非 compact 路径去共享 atomic RMW**。

---

## 13. 动态超级节点大小调研结论

报告：`/home/abc/gsim-probe/SUPERNODE-SIZING.md`

核心判断：

1. 固定 48 的根本问题不是数值，而是“全局一个值 + 只看拓扑顺序 + 热区仍插桩”；
2. 最优组大小主要由**活动的空间相关长度**决定，平均活动率只是次要因素；
3. 不能用原子级平均活动率套独立模型：g=32、5% 时独立模型会算出 g*≈6，实测却是 g=64 最好（组内强相关、整组同变）；
4. 不重编译改粒度可行，但改的是**检查/求值层级**：生成一份 body，运行时用 `level = off/coarse/fine` 选择位图；
5. MT 不要把小块跨 MTask 合并；MTask 已由 `V3OrderMTaskContraction` 收敛到约 50 个/线程；MT 优先项是热 MTask 关闭活动位、私有位图、MTask 内合并。

候选方案（按可行性）：

| 排序 | 方案 | 关键点 | 预期 |
|---:|---|---|---|
| 1 | C2 word/sub-run DP | `gain(l,r)=P0*(r-l+1)-1`，热组单独、冷组成段 | 1–5%，零语义风险 |
| 2 | C1 每区域 g + GSIM 硬收缩 + ROI | `Delta(A,B)<0` 合并；outdeg=1/indeg=1/同前驱兄弟硬收缩；ROI 为负不插桩 | 5–15% |
| 3 | C3 离线 profile | 2% 周期 MinHash/Jaccard，两遍编译 | 验证/校准 |
| 4 | C5 MT 专线 | 热 MTask 关闭、私有 fine bitmap、MTask 内合并 | 5–20% |
| 5 | C4 运行时 level 控制器 | 两级位图 + 阈值 + 滞回 | phase 变化时 10–30% |

推荐顺序：C2 + C1 static-basic → C3 验证 → C4（确认有 phase 变化再做）→ C5 独立 PR。

---

## 14. C1–C4 分组实验

分支：`experiment/sizing-c12`（worktree `/home/abc/verilator-size-c12`），commit `25d6c558f`
开关（隐藏，默认关）：`--opt-activity-c1`、`--opt-activity-c2`

### C2：活动感知的 coarse-check 分段

- 在 `rebuildCfunc()` 中对每个 32-bit word 内的连续 bit 做 DP：
  `gain(l,r) = P0(l,r)*(r-l+1) - 1`，只接受 `gain > 0`；
- DP 候选包含“整 word 一个 run”，不叠加外层 word check；
- 无 profile 时用二值 hotness：seed / succs>4 / trackedOutputs>4 视为 hot（P0=0），其余 cold（P0=0.9）；
- 热组不进入粗检查 run，冷组连续段发 `if (bits[w] & mask)`；
- 新增统计 `Activity, Coarse checks`。

结果：

| 设计 | C2 收益 |
|---|---:|
| 同质相关链 | ≈0（DP 退化成原 word check） |
| c2micro（每 word 1 热 + 31 冷，5%） | −3.7% CPU 时间 |
| 混合异质（10%/20%） | −1.6% / −2.1% |
| 纯热设计 | 不再发无意义 word check，收益 ≈0 |

### C1：按区域 g + GSIM 硬收缩 + ROI

- 每区域 `g_p = min(--opt-activity-group, componentWork)`；
- Stage 0：在 barrier 分隔段内建依赖边，只合并执行顺序相邻且 `outdeg==1` / `indeg==1` 的原子；
  兄弟合并按前驱簇集合分组，只合并相邻且前驱集合相同的簇；
- Stage 1：相邻簇按 `Delta < 0` 贪心合并，受 `S_max` 限制；静态先验 `alpha_hot=0.9 / alpha_cold=0.1`，
  共享变量 `rho=1`，否则 `rho=0`，常数 `c_w=16, c_s=8, c_p=1, c_g=1`；
- Stage 2：超过 `S_max` 的簇优先在弱边拆，否则按 `S_max` 强制切；
- Stage 3：按 plan 计算收益/成本，`benefit <= cost` 时关闭该 plan 的活动插桩；
- 新增统计 `Activity, Disabled plans`、`Activity, Hot supernodes`。

结果：

| 设计 | C1 收益 |
|---|---:|
| 同质链 | ≈0 |
| 异质 128 区域（10%/20%） | −4.7% / −5.3% |
| c2micro（5%/10%） | −14.2% / −6.6% |
| 纯热 plan | ROI 关闭插桩，回到关闭水平 |

### C1+C2 组合

| 设计 | 活动率 | 默认 48 | C2 | C1 | C1+C2 |
|---|---:|---:|---:|---:|---:|
| 同质链 | 5% | 75.35 ms | +2.3% | +2.4% | 0.0% |
| 同质链 | 10% | 135.70 ms | +0.6% | +0.3% | +0.3% |
| 异质 128 区域 | 10% | 169.54 ms | −1.6% | −4.7% | −6.3% |
| 异质 128 区域 | 20% | 203.66 ms | −2.1% | −5.3% | −6.0% |
| c2micro | 5% | 70.99 ms | −3.7% | −14.2% | −18.0% |
| c2micro | 10% | 85.51 ms | +0.6% | −6.6% | −9.3% |
| 全热 | 100% | 740.83 ms | −1.3% | −2.9% | −3.1% |

参考：同一链式设计关闭活动插桩约 1163–1183 ms，活动门控本身有 8–9x；C1/C2 是基础之上的增量。

### 结论与限制

1. C2 只在“word 内冷热混合”时有 1–4% 收益；同质设计退化，依赖 hotness 质量。
2. C1 在异质设计上 5–6%，c2micro 上 14%；同质设计为 0。
3. C1 的收益主要来自组边界变化减少 tracked-write（156/163 → 130），不是 Delta 公式本身，换设计可能消失。
4. C1 的 ROI 是 plan 粒度，同一 plan 内一半热一半冷时无法只关热组件；需要下放到 component 粒度。
5. 同质链上 ±2% 是噪声，低于 1% 的差异不算收益。
6. 正确性：9 个设计 × 5 种配置 checksum 全部一致；`t_opt_activity_*`（含新增 c1/c2 测试）通过；dist 与 clang-format 通过。

---

### C3：离线 profile 驱动的按区域选 g

分支：`experiment/sizing-c3`（worktree `/home/abc/verilator-size-c3`），commit `03db531f7`
开关（隐藏）：`--opt-activity-profile=write` / `--opt-activity-profile=read:<path>`

**Pass 1**：生成模型在 `_eval_final` 写 `VactProfile.txt`：

```text
# VactProfile 1
plan_id supernode_id executions cycles
0 0 46998 1000000
```

- `executions`：该 supernode body 实际执行次数；
- `cycles`：所属 plan 的入口次数；
- 64-bit 计数器 `__VactExec[]` / `__VactPlanCycles[]`；
- 不改变功能输出。

**Pass 2**：读 profile，按候选 `g ∈ {16,32,48,64,96}` 重新装箱：

- `alpha_i = executions / cycles`；
- 候选组的 `alpha_G` 取组内初始 supernode 的 `max(alpha_i)`（无 bitvector 时的相关性代理）；
- 代价：
  `T_p(g) = sum_G [ c_g + alpha_G * W_G * (w*c_w + k*c_s) + alpha_G * c_p ]`；
- 常数：`c_g=1.0, w*c_w=15.2, k*c_s=4.0, c_p=1.0`；
- ROI：`T_best >= T_off` 时关闭该 plan 的活动位。

结果（8 region × 192 级链，2 plan，单线程，5M cycles，5 次中位数）：

| 设计 | 实测 alpha | 选中 g | disabled | 默认 48 | profile g | 加速 |
|---|---:|---:|---:|---:|---:|---:|
| act5 | 4.7% | 96 | 0 | 1201.88 ms | 1102.69 ms | 1.090x |
| act10 | 9.77% | 96 | 0 | 1405.41 ms | 1384.12 ms | 1.015x |
| act20 | 19.93% | 96 | 0 | 2002.00 ms | 2019.15 ms | 0.992x |
| phase | 10.17% | 96 | 0 | 1430.72 ms | 1427.67 ms | 1.002x |
| hot | 100% | 96 | 2 | 6616.66 ms | 6586.52 ms | 1.005x |

结论：

1. 三档活动率都选中 `g=96`：分量长度超过 96 atoms，合并只减少 guard，不增加活跃 work；
2. 实际收益很小，act5 的 9% 接近代码布局/噪声；act20 略慢；
3. `phase` 没有收益：C3 是静态 per-plan 选择，A/B 两段平均活动率相同，无法在一个运行中切换——这正是 C4 要解决的；
4. `hot` 设计 ROI 正确关闭两个 plan，checksum 一致；
5. profile build 额外开销约 +0.3% ~ +2.1%。

限制：

- 只支持单线程；
- Pass 1/2 必须使用相同设计和 `--opt-activity-group`，否则 supernode id 对不上；
- 只有每-supernode 计数，没有 atom 位图，`alpha_G` 和相关性是近似；
- 文件名固定为当前目录 `VactProfile.txt`，依赖模型调用 `final()`；
- 对 phase 内变化不敏感。

---

### C4：两级位图 + 运行时 level 控制器

分支：`experiment/sizing-c4`（worktree `/home/abc/verilator-size-c4`），commit `b5029c2e0`
选项（隐藏）：

```text
--opt-activity-level=off|coarse|fine|auto   默认 fine
--opt-activity-coarse=<k>                    默认 16
--opt-activity-epoch=<N>                     默认 256
```

实现：

- fine 位：`__VactBits`（原有，每组 1 bit）；
- coarse 位：`__VactCoarse`（每 k 个 fine 组 1 bit，按 plan 分配）；
- 每个 supernode 只生成一份 body：

```cpp
if (level == 0 || (coarse[cw] & cmask)) {
    coarse[cw] &= ~cmask;
    if (level <= 1 || (fine[w] & gmask)) {
        fine[w] &= ~gmask;
        body;
        if (chg) { fine[sw] |= smask; coarse[csw] |= csmask; }
    }
}
```

- `auto` 模式每个 epoch 做一次 probe，统计 `gamma`（fine 执行比例）和 `beta`（coarse 活跃比例）；
- 决策：`gamma > 0.7 → level 0`；`beta < 1 - 1/k → level 1`；否则 `level 2`；
- 滞回：连续 2 个窗口才切换，切换后至少保持 4 个窗口；
- 环境变量 `VERILATOR_ACTIVITY_LEVEL=0/1/2` 可强制层级并关闭自动控制。

结果（单线程，200k cycles，15 次中位数，约 802 个 supernode，coarse=8，epoch=64）：

| 活动率 | none | L0 | L1 | L2 | auto | auto vs L2 |
|---:|---:|---:|---:|---:|---:|---:|
| 5% | 31.86 ms | 220.09 ms | 44.91 ms | 45.25 ms | 46.67 ms | +3.1% |
| 10% | 32.22 ms | 219.37 ms | 53.71 ms | 53.48 ms | 55.48 ms | +3.7% |
| 20% | 31.83 ms | 223.17 ms | 69.93 ms | 70.11 ms | 74.55 ms | +6.3% |

补充场景：

| 场景 | none | L0 | L1 | L2 | auto | auto vs L2 |
|---|---:|---:|---:|---:|---:|---:|
| 前半 5% / 后半 100% | 31.95 ms | 237.25 ms | 149.24 ms | 149.81 ms | 160.34 ms | +7.0% |
| 全程 100% | 31.61 ms | 256.78 ms | 258.61 ms | 259.45 ms | 279.39 ms | +7.7% |

结论：

1. 两级位图和运行时切层逻辑正确，能按 phase 从 fine 切到 coarse，再到 off；
2. 但 `auto` 在每个 body 前要判断 probe 标志并维护计数，开销约 7%，**比固定 level=2 更慢**；
3. 在这些“body 工作占主导”的 workload 上，coarse 已经过滤掉大部分冷组，L1 与 L2 几乎无差别；
4. 只有当 guard/bit-test 成本相对 body 很大、且 phase 对比足够强时，auto 才可能回本。

### C1–C4 汇总与建议

| 方案 | 收益 | 结论 |
|---|---|---|
| C1（硬收缩 + 合并 + ROI） | 异质设计 4.7–6.6%，c2micro 14% | 值得保留，作为 opt-in |
| C2（word/sub-run DP） | 冷热混合 1–4% | 值得保留，和 C1 可叠加 |
| C1+C2 | 异质 6–6.3%，c2micro 18% | **最佳组合** |
| C3（离线 profile） | act5 9%，其余约 0–1.5% | 工具价值大于性能价值 |
| C4（运行时切层） | auto 比 L2 慢 3–8% | 暂不建议默认启用 |

建议：

1. 把 C1+C2 作为活动位 pass 的可选优化（隐藏/实验开关），优先于 C3/C4；
2. C3 保留为离线调参工具，不进入默认路径；
3. C4 保留实验实现，等出现“guard 成本占主导 + 强 phase 变化”的真实设计再评估；
4. 下一步仍应优先做真实设计验证和位级拆分。

---

### 合并实现（C1+C2+C4）

分支：`experiment/sizing-combined`（worktree `/home/abc/verilator-size-combined`），commit `8debcc08f`
新增隐藏开关：`--opt-activity-combined`（等价于 C1 + C2 + C4 fine）

检查顺序：

```text
coarse if (C4) → C2 run/word mask if → fine if → body
```

- C1 的 ROI 关闭 plan 时，不生成 fine/coarse 位；
- combined 固定 level=2（fine），auto 控制器不默认启用；
- 同一层只生成一次检查。

轻量测量（8 region × 128 级，20k cycles，3 次最小）：

| 配置 | 5% | 20% |
|---|---:|---:|
| 默认 48（level=off，无门控） | 18.2 ms | 19.1 ms |
| C1+C2（level=off） | 15.0 ms | 16.0 ms |
| C4 fine | 7.3 ms | 9.6 ms |
| combined | **7.1 ms** | **9.5 ms** |

说明：

- 这张表里 `level=off` 表示关闭活动门控，所以前两行不是“门控后的性能”；
- C4 fine / combined 才是实际门控性能；
- 在该设计上 coarse 门控是主要收益，C1+C2 在 C4 之上再快约 3%；
- checksum 全部一致。

测试：

```text
t_opt_activity_basic / pipe / c1 / c2 / level / combined
t_dist_test_style / t_dist_copyright
clang-format / git diff --check
```

结论：

1. C1+C2+C4 可以正确合并，检查顺序清晰，无重复检查；
2. 在该轻量设计上 combined 略优于 C4 fine（约 3%）；
3. 但 C1/C2 的增量依赖设计异质性，不能外推到所有设计；
4. 合并实现仍是实验分支，未进入 PR。

---

## 15. 与 GSIM 论文实现对比（历史：活动位实现，不是 EIR）

**阅读提示**：本节对比的是 #9474 的 post-schedule 活动位实现（C1–C4），
不是最终的 EIR 后端。EIR 在 8.18 之后取代了这条路线；最终数字见第 0/10 节。
下表中的“我们”均指活动位实现，不要和 EIR 的 2.6588 s 混在一起。

对比对象：GSIM（Chen et al., arXiv:2508.02236）与基于 Verilator 的活动位实现（#9474 + MT 分支 + C1–C4 实验）。

### 15.1 相同点

两者都属于 essential-signal / activity-bit 路线：

- 把逻辑划分为超级节点，每个超级节点一个活动位；
- 执行前检查活动位，未激活则跳过；
- 求值后比较输出是否变化，变化则激活后继；
- 用多 bit 粗检查减少活动位检查次数。

### 15.2 定位差异

| 维度 | GSIM | 我们 |
|---|---|---|
| 形态 | 独立仿真器 | Verilator 内部 pass |
| 输入 | Firrtl | Verilog/SystemVerilog |
| 中间表示 | 自己的 RTL 节点图 | 调度后的 AST |
| 门控单元 | RTL 节点/超级节点，含寄存器 | ACT 语句组；MT 下是 hoisted clocked 块 |
| 线程 | 单线程 | 单线程 + MT |
| 成熟度 | 论文级，真实设计验证 | 实验分支，合成基准验证（EIR 后来跑到 NPC 三 image） |

关键差异：GSIM 的节点是“寄存器或逻辑单元”，可以在图上做划分、冗余消除、内联/提取和位级拆分；我们的 atom 是调度后的赋值语句，顺序已固定，只能在 CFunc 内切组。这个层次差异决定了后面很多能力差异。

### 15.3 功能对比

| 能力 | GSIM | 我们 |
|---|---|---|
| 超级节点活动位 | 有 | 有 |
| 多 bit 粗检查 | 8 bit 单条件 | 32-bit word 段检查；C4 两级位图（coarse 可配） |
| 分组算法 | 增强 Kernighan + 3 条硬收缩规则 | 拓扑切块（默认 48）；C1 硬收缩+贪心合并+ROI；C2 sub-run DP；C3 离线 profile；C4 运行时 level |
| 变化检测 | 每节点 old/new 比较 | 无分支 `chg \|= (v != old)`，只比较后继实际读取的输出 |
| seed/保守处理 | 图分析 | 未知写者/控制流/不可跟踪类型/public 写 → 恒活跃 |
| reset 慢路径 | 有（每周期检查 reset 信号） | 未实现（reset 在被门控块内） |
| 冗余节点消除 | alias/dead/shorted/unused | 依赖 Verilator 现有 pass，无活动位专用消除 |
| 节点内联/提取 | 代价模型 | 未实现（Verilator 自身有内联/常量折叠） |
| onehot 等表达式简化 | 有 | 依赖 V3Const/V3Gate 等现有优化 |
| 位级拆分 | 有（BOOM 收益显著） | 未实现 |
| 单线程 ACT 门控 | 有 | 有（#9474） |
| NBA/寄存器门控 | 有（节点级） | 单线程无；MT 通过 hoist 门控 clocked 计算，commit 仍每周期执行 |
| 多线程 | 无（论文明确只做单线程） | 有（MTask 块级 gate + 每 supernode 原子字） |
| 真实设计验证 | XiangShan/Rocket/BOOM，Linux/CoreMark/SPEC | 活动位实现仅合成；EIR 已跑 NPC 三 image，P17 XiangShan M2 未通过 |

### 15.4 机制差异详解

1. 超级节点构造

   - GSIM 在 RTL 图上先做 3 条硬收缩（outdeg=1、indeg=1、同前驱兄弟），再用 Kernighan 划分，最大组大小可调，实测最优 20–50。
   - 我们在调度后的 CFunc 内按拓扑顺序切 48 条赋值；C1 用类似的 3 条规则做硬收缩，再加“合并收益 < 0”的贪心合并和 ROI 关闭。C1 是 GSIM 规则在语句图上的近似，不是真正的图划分。
   - 影响：GSIM 可以把弱连接但同开同关的节点放在一起；我们只能在已有顺序上做局部合并。

2. 活动传播

   - GSIM 每个节点保存旧值，求值后比较，变化则激活所有后继。
   - 我们只在“生产者-后继”之间比较后继真正读取的输出，生成 `chg |= (v != old); old = v;`，然后按 word/mask 设置后继位。好处是比较次数和影子变量更少；坏处是 supernode 粒度下，一个输出变化会激活整组，af 膨胀比 GSIM 的节点粒度大。
   - 两者都用无分支 OR 累积变化，避免分支预测压力。

3. 粗检查

   - GSIM 用 `if (active[7:0] != 0)` 一次查 8 个超级节点位，命中后再逐个查。
   - 我们原有实现用 32-bit word 段检查，一次查 32 个组；C4 把它扩展成两级：coarse 位（默认每 16 个 fine 组一位）+ fine 位，并可在运行时选 off/coarse/fine。粗检查越宽，检查次数越少，但误激活越多；这是同一个 trade-off。
   - C4 的自动控制器在当前基准上比固定 fine 慢 3–8%，说明“动态切层”本身有开销，只有在 phase 对比很强、guard 成本占主导时才值得。

4. reset

   - GSIM 快速路径假设 reset 无效，周期末统一检查 reset 信号并激活所有后继；这把每个寄存器的 reset 检查降为每个 reset 信号一次。
   - 我们没有做这个慢路径；reset 逻辑仍在被门控的块内。MT hoist 支持同步/异步 reset，但没有把 reset 检查移出快速路径。这是单线程性能差距的一个来源。

5. 位级拆分

   - GSIM 对每个 bit 做数据流分析，把只依赖部分 bit 的路径拆开，避免高位变化激活只读低位的后继；论文说 BOOM 收益显著，XiangShan 也有明显收益。
   - 我们完全没有实现位级拆分。对于宽总线（尤其是 concat/切片），我们的活动位是整组/整信号粒度，误激活会比 GSIM 多。这是目前最大的单线程差距。

6. 节点级优化

   - GSIM 有冗余节点消除、按代价模型选择内联/提取、onehot 模式识别。
   - Verilator 本身有常量折叠、门级优化、内联等，但这些不是活动位粒度的节点级变换，也不等价于 GSIM 的代价模型内联/提取和位级拆分；我们的 pass 不额外做这些，而且在调度后的 AST 上做节点级变换更困难。

7. 多线程

   - GSIM 明确只做单线程；论文把 RepCut 等 MT 工作列为正交方向。
   - 我们的 MT 版本：在调度前把 flat clocked always 块拆成“纯计算块 + NBA commit 块”，计算块作为独立 CFunc 用块级活动位在 NBA MTask 中门控；`--threads` 下每个 supernode 一个 `std::atomic<uint32_t>` 字，避免同字竞争；位更新用 release store/fetch_or，读取用 atomic load；数据顺序仍由 MTask 依赖保证。
   - 这使活动位和 Verilator 的 MTask 并行叠加，而不是二选一。当前 MT 只覆盖可 hoist 的 flat clocked 块，commit 仍每周期执行；不是 GSIM 那种“寄存器节点也能跳过”的完整门控。
   - 论文的对比是 GSIM 单线程 vs MT Verilator（SPEC 平均 1.18x vs 8T Verilator）；我们的对比是“MT + 门控” vs “MT 无门控”，两者不是同一坐标系。

### 15.5 性能数据对比（不同基准，不可直接比较）

| 来源 | 基准 | 结果 |
|---|---|---|
| GSIM 论文 | XiangShan boot Linux | 7.34x vs Verilator 单线程 |
| GSIM 论文 | Rocket CoreMark | 19.94x vs Verilator 单线程 |
| GSIM 论文 | XiangShan SPEC CPU2006 | 平均 3.72x vs Verilator 单线程；1.18x vs Verilator 8 线程 |
| 我们（单线程） | 4096 级组合链 | 1% 26.38x、5% 12.68x、10% 7.74x、20% 4.30x、50% 1.86x、100% 0.96x |
| 我们（MT） | 32×1536 clocked cone，10% | 8T both 35 ms vs off 136 ms（约 3.9x）；1→8 缩放 2.4x |
| 我们（MT） | 同设计，50% | 16T both 81.4 ms vs off 176.4 ms（2.17x） |

注意：

- 我们的数字是合成基准，GSIM 是真实处理器；不能把 26x 和 7.34x 直接比；
- GSIM 实测活动因子约 4.61%（CoreMark on XiangShan），与我们的 5% 档接近，但设计不同；
- 我们的高倍率来自合成链的极低活动率和极长依赖链；GSIM 的绝对性能来自完整的三级优化 + 真实设计。

### 15.6 结论

1. 同一路线，不同层次：GSIM 是“从 RTL 图出发的完整单线程仿真器”，我们是“Verilator 调度后 AST 上的超级节点门控 + MT 扩展”。
2. 单线程能力：GSIM 在超级节点、节点、位级三层都做了优化；我们目前主要是超级节点层，节点级依赖 Verilator 现有 pass，位级和 reset 慢路径缺失。因此在真实设计上，我们的单线程收益预计低于 GSIM。
3. 多线程是我们的独有优势：GSIM 不做 MT；我们把门控放进 NBA MTask，低活动率下 8T 约 3.9x、50% 下 16T 约 2.17x（相对 MT 无门控）。这是论文没有覆盖的方向。
4. 分组算法：C1 的硬收缩规则来自 GSIM，但我们的实现是语句图上的近似；C2/C3/C4 是论文之外的补充。C1+C2 目前最稳，C4 的运行时控制器还没有回本。
5. 下一步优先级：
   - 位级拆分（最大单线程差距）；
   - reset 慢路径；
   - 真实设计验证（RTLMeter/Rocket/XiangShan）；
   - MT 的 P1 dispatch 剪枝和活动感知调度；
   - 把 C1+C2 整理成可合入的实验开关。

### 15.7 NPC microbench 实测（ysyx-workbench，2026-12-04 活动位实现）

**注意**：本节是活动位实现（#9474/hoist）在 1.744M-cycle microbench 上的历史实测，
不是 EIR 当前的 1.510M-cycle gate；这里的 GSIM 2.50 s 不能和第 0/10 节的
2.8286 s 直接比较（负载/版本/时点不同）。

香山尝试中止：GSIM 生成 XiangShan 模型时 RSS 超过 20GB，触发 OOM，已停止。改用 `ysyx-workbench/npc` 的已有 bare-metal 配置和 AM microbench。

配置与负载：

- DUT：`ysyx-workbench/npc` direct NPC，RV64GC，64 MiB RAM，MMU + ICache，无 SBI/DiffTest；
- 负载：`am-kernels/benchmarks/microbench`，`mainargs=test`，10 个 benchmark，约 1.74M cycles；
- 运行：单线程，`taskset -c 2`，5 次取 min/median；
- baseline 与 GSIM 使用仓库已有构建；activity/hoist 用我们的 Verilator 重新构建。

| 配置 | min | median | 相对 baseline（median） | cycles |
|---|---:|---:|---:|---:|
| baseline Verilator 5.054 | 12.65 s | 12.72 s | 1.00x | 1,744,054 |
| #9474 ACT-only | 12.49 s | 12.55 s | 1.01x（无插桩） | 1,744,054 |
| ours hoist（MT 分支，单线程） | 13.72 s | 13.85 s | 0.92x（慢 8.1%） | 1,744,054 |
| GSIM | 2.50 s | 2.53 s | 5.03x | 1,744,054 |

关键发现：

1. **#9474 的 ACT-only pass 在这个 NPC 上不适用**：生成的 C++ 没有 `_eval_body__act`，也没有 `__VactBits`。NPC 的逻辑集中在 NBA/clocked 区域，单线程 ACT 门控没有可插桩的对象。1% 的差异来自 Verilator 版本/构建噪声，不是活动位收益。
2. **hoist 版本确实插桩了**：生成代码里有 2817 个 `__VactBits`、1715 个 `__VactNext`、390 个 `__VactRegOld`，说明 clocked 块被门控。但它比 baseline 慢 8.1%，因为 microbench 期间 NPC 几乎每拍都在工作，门控的影子比较和活动位维护开销大于跳过的计算。
3. **GSIM 在这个测试上快 5.03x**：这是同一份 NPC RTL、同一个 microbench 镜像、同一单线程条件的结果。GSIM 的超级节点、节点级和位级优化即使在活动率不低时也能带来明显收益。
4. **结论不是“活动位无效”，而是“活动位依赖低活动率”**：合成链在 5% 活动率下 12.7x；NPC 跑 microbench 时核心持续活跃，活动位没有足够的冷工作可跳过。要用活动位赢 GSIM，需要低活动率 workload 或更大比例的空闲 cone。

限制：

- 只测了 `test` 规模，约 1.74M cycles，不能外推到 CoreMark/Linux；
- baseline 和 GSIM 是仓库已有构建，activity/hoist 用我们的 Verilator 重新构建；Verilator 版本略有差异（5.054 vs 5.055 devel）；
- hoist 版本来自 `experiment/sched-activity-mt`，不是 #9474 的 ACT-only 范围；两者要分开看；
- 没有做多线程测试。

---

## 16. 工作状态

**今天已完成（2026-12-06）**：

1. **P10 autotune**：判定 negative；BOLT 后仅 +0.4%；默认 g192 不变；工具 opt-in 保留。
2. **P11 BOLT**：plain LTO 1.270x（3.040 s），release `--bolt` opt-in。
3. **P14 casefold**：完整 NPC +7.89%、CoreMark5 +6.15%；已默认化并合 master `e3f6540`。
   P14 g192 gate 为 1.033x / 1.017x / 1.039x（历史）。
   **P14b** 在 casefold 模型上重扫出 g128/c4，再 +2.2%；最终同场 gate 为
   1.064x / 1.039x / 1.069x（PGO 2.6588 s vs GSIM 2.8286 s），已合 master `795c6b7`。
4. **P18 固定成本**：issue/fetch-bound；表达式 57.4%；BOLT 1.245x 是唯一 ≥5% 杠杆；`87448e0`。
5. **P19 MT 矩阵**：A/B/D 有效、C/F 无效；RepCut B 中性、D +3%；分支 `35bf421`。
6. **P15/P16/P12/P13/P9/P8**：负结果/报告均已落盘。

**进行中**：

1. **P17 第二真实设计（已停止）**：M2 通过，XiangShan bit-identical（404 B UART、
   293,571 cycles、FNV/sha 与 Verilator 相同）；根因是 0x10000000 的 DPI-C 启动
   flash 未建模，已修。`-O1` 455.1 s vs Verilator 83.6 s（5.45x 慢），M3 因容量
   压力停止；commit `9f58f49`，未合 master。
2. **P21 Rocket（已收尾，负结果）**：同一份 Rocket RTL + microbench，
   Verilator -O3 18.601 s、GSIM -O3 5.495 s、EIR 36.467 s；
   EIR 慢 1.96x / 6.64x，且模型内存写丢失；commit `e06a1b7`，未合 master。
3. **统一 reports 提交**：p8/p9/p12/p13/p15/p16/p18/p19/p21 的负结果与报告待归档。
4. **通用引擎重设计（讨论稿，未启动）**：见第 21 节；核心结论是当前 EIR
   不是通用加速器，需调度前图 IR + 设计特征决策 + fallback；先 2 周 spike，
   未排期、未写代码。

**已关闭**：#9474、#9479 默认关闭保留；B 方案 bounded port 已停；
MT 空间划分/RepCut、P12 执行层、P9 小组、P8 布局、P15 v2 均已写负结果。

---

## 17. 分支、commit 与文件

主仓库（Verilator 相关旧分支，保留）：

| 路径 | 分支 | HEAD | 说明 |
|---|---|---|---|
| `/home/abc/verilator` | `fix-cppm-input` | `08ba8ad46` | 主仓库 |
| `/home/abc/verilator-sched-work` | `feature/activity-mt` | `f481424b0` | #9479，默认关闭 |
| `/home/abc/verilator-activity-graph` | `experiment/activity-graph` | `4465bf0ab` | B 方案原型 |

EIR 后端仓库 `/home/abc/gsim-sv-proto`（master `e3f6540`，已 push）：

| 分支 | HEAD | 内容 |
|---|---|---|
| `master` | `795c6b7` | P14 casefold + P14b g128 + 同场 GSIM gate |
| `p8` | `7ac8b39` | clang PGO 跨 image / v3 可移植性 |
| `p9` | `d3b0198` | 小组 + 每组函数负结果 |
| `p10` | `5e76080` | autotune（negative，opt-in） |
| `p12` | `636998c` | 执行层测量（mux/LUT/SWAR） |
| `p13` | `8799d57` | 前端差分 census |
| `p14` | `e3f6540` | casefold 默认化与组合 gate（已合 master） |
| `p14b` | `795c6b7` | g128/c4 参数重扫与同场 gate（已合 master） |
| `p16` | `49e7f65` | RepCut 可行性负结果 |
| `p17` | `9f58f49` | XiangShan M2 bit-identical；M3 停止（未合） |
| `p18` | `87448e0` | 固定成本分解（未合） |
| `p19` | `35bf421` | 设计套件 MT 矩阵（未合） |
| `p20` | `84c08ab` | 原版 Rocket TestHarness 生成（未合） |
| `p21` | `e06a1b7` | Rocket 三方对比；EIR 负结果（未合） |
| `mt-lead` | `e06d445` | MT + 合成并行 benchmark |
| `v2-design` | `a01af0e` | V2-D 设计（负结果） |

关键报告：

```text
RELEASE.md / MT-REPORT.md / SYNTH-MT.md
STAGE2-REPORT.md / STAGE3-REPORT.md / STAGE4-REPORT.md
P5..P9、P12、P13、P15、P16、P17、P18、P19 报告
FE-CENSUS.md / V2-DESIGN.md / AUTOTUNE.md
```

---

## 18. 复现

基准：

```text
/tmp/opencode/schedbench/bench20k   32 bank × 1536 级，10% 活动率，20k cycles
/tmp/opencode/schedbench/bench50    同设计，50% 活动率
/tmp/opencode/schedbench/bench256   256 bank × 256 级，10% 活动率
```

构建：

```sh
VERILATOR_ROOT=/home/abc/verilator-sched-work \
/home/abc/verilator-sched-work/bin/verilator_bin \
  --binary --timing --threads N --build-jobs 16 --top-module t \
  [--opt-activity --opt-activity-hoist] t.sv -Mdir obj -CFLAGS -O3
```

运行：

```sh
./obj/Vt    # 输出 RESULT 4a83c914
```

测试：

```text
t_opt_activity_basic / _basic_off / _high / _pipe / _trace
t_opt_activity_array / _public / _wide / _group_bad
t_opt_activity_mt (--vltmt) / _mt_compact (--vltmt)
```

---

## 19. 经验教训（完整复盘，2026-12-06）

### 19.1 有效路径（真正带来收益的）

```text
1. 复用 Verilator 前端（不重写 SV 语义）
2. EIR：物化节点 + 融合表达式树
3. 每 group 活动位 + 8-bit 粗检查 + maskor 分支激活
4. g192 -> casefold 后重扫到 g128/chunk4
5. lazy-pre + producer-side commit 候选表
6. clang + LTO + clang PGO(v3)
7. casefold（F -37.1%）
8. BOLT（plain LTO 1.27x；g128 后也超过 GSIM）
9. MT opt-in（可分区设计 2.85–4.02x）
```

结果（同场交错）：PGO g128 2.6588 s（GSIM 1.064x）、BOLT g128 2.7682 s（1.022x）、
plain g128 3.4900 s（0.811x）；对 Verilator-clang 约 3.7x，对 Verilator-GCC 约 4.7x。

### 19.2 失败探索清单（全部有实测）

| 方向 | 做法 | 结果 | 为什么失败 |
|---|---|---|---|
| Verilator 调度后 gating | #9474/#9479/B1/B2/B3 | 最好 +2%，多数负 | 检查已被 CFunc 摊薄，块太粗 |
| 整块 comb marking | B2 | BB -2.6~-3.4% | settle replica / 多级组合输入破坏 ownership |
| FF-boundary cone | B3 | +1.1% / -3.3% | cone 太粗，活动率高 |
| sub-cone / per-node gating | Stage 3 | A -17.8%，wall +80.7% | stack-local 闭合 + 分发成本 |
| 代数缩减（slice(mux) 等） | P3 | A -8.44%，wall +4.07% | 便宜 op，GCC 已折叠 |
| bit-level 拆分 | Stage 3 | 0.146% A | 无不相交消费位段 |
| reset 慢路径 | Stage 4 | 上界 1.7–2.1% | 不值得实现 |
| op-class 成本模型 | S4-D | -0.15% | 贵 op 只占 0.26% F |
| 小组 + 每组函数 | P9 | g48 0.688x | 每组固定开销 > 省下的 op |
| 字段缓存 / 压缩 | P7/P8 | -0.2% ~ -21% | clang 已自动转发；布局被转换成本抵消 |
| 布局/大页/预取/热重排 | P5/P6 | 全部 ≤1% 或负 | 不是瓶颈 |
| MT 空间划分 | MT | NPC 0.78x | 跨 slice 字段 + 每拍 settle |
| RepCut | P16 | P=2 上限 1.19x | 并行性在时间（波前），不在空间 |
| LUT(k=6) | P12 | 0.35% 静态 op | support set 太大 |
| SWAR | P12 | 结构不支持 | 1-bit op 依附于 32/64-bit 操作数 |
| lazy-arm | P12 | full 0.0% | mux 本来就惰性 |
| 规范化 + ungated (v2) | P15 | F -14%，wall 0.980x | 省的是 clang 已折叠的 op |
| Verilator 内 post-schedule MT | P1 | predicates=0 | always-active prologue |

### 19.3 方法论教训

1. **先测量再实现，而且要测对指标。**
   A（active ops）不是 wall 代理：A −14.5% 时 wall 持平。P18 更正：op 求值不是 13%，
   表达式行占每步 57.4% 指令；当时把 P10 的边际系数误当成时间占比。真正的限制是
   issue/fetch（L1i 2,642 miss/步）。

2. **先判断结构，再写代码。**
   post-schedule gating 的结构上限（检查已摊薄、块太粗）本可以在第一周用只读统计判死。

3. **不要在单一 benchmark 上下结论。**
   NPC 差点把 MT 判死；32-bank 设计 T=4 2.85x 说明是设计不匹配，不是架构不行。
   应该建“设计谱系”：紧耦合、可分区、波前、松耦合。

4. **目标要匹配参照物。**
   GSIM 是多年专用 FIRRTL 模拟器；从 93–97% 到最终同场 106.4% 用了 casefold
   与一次参数重扫。把“必须超过”当成功标准，会让中间的好结果看起来像失败；
   但最终结论仍要限定在 NPC 这个设计家族。

5. **合成设计会骗人，但真实设计也会骗人。**
   NPC 只代表一类设计；两个真实设计 + 合成谱系才够。

6. **先修工具的正确性，再优化。**
   E3 的 id 冲突让 F 126k→47k 的“优化”其实是损坏；没有等价测试就会把 bug 当收益。

7. **构建/布局是被低估的杠杆。**
   BOLT 一项 1.270x，远超大多数 pass；先做便宜的构建优化。

8. **先冻结正确性，再谈性能。**
   自始至终保持 bit-identical + 默认路径不变，才敢反复试错。

9. **跨设计要过两道门：正确性，然后是性能。**
   P17 的 1.05M ops SoC 先补掩码 SRAM 写，再补 0x10000000 的 DPI-C 启动 flash，
   才做到 404 B UART bit-identical；但 `-O1` 仍比 Verilator 慢 5.45x。
   P21 Rocket 更直接：EIR 慢于 Verilator 2x、慢于 GSIM 6.6x，而且内存写
   还没对。提取成功不算跨设计成功，正确性通过也只是第一道门。

### 19.4 如果重来一次

```text
第 1 周：
  只读测量：每拍 active ops、op 占比、检查成本、设计并行性
  用这些数据判断“post-schedule gating 是否值得做”

第 2 周：
  直接做 EIR + fusion（跳过 bounded-port 的漫长试错）

第 3 周：
  maskor + g 扫描 + P7

第 4 周：
  clang/LTO/PGO/BOLT + 多设计验证
```

可以省掉大约一半的探索时间。

### 19.5 对外表述建议

```text
“在开源编译型 SV 仿真器中，我们在 NPC 上：
 PGO 约比 Verilator-clang 快 3.7x、比 Verilator-GCC 快 4.7x（跨 session 近似）；
 同场交错测量中比 GSIM 快 6.4%，BOLT 也比 GSIM 快 2.2%。
 跨设计（XiangShan/Rocket）正确性或性能仍未成立，
 这是 2-state 可综合子集、单设计家族的结果。”
```

不要用“全世界最快”“压倒性”这类词；加上“子集、单设计家族、PGO 训练”的限定，
反而更可信。

---

## 20. 变更记录

**阅读提示**：变更记录按时间追加，数字都是当时版本的结果；当前口径见第 0/10 节，
不要用旧条目覆盖新结论。

- 2026-12-04：创建本文档，汇总阶段 0、单线程实现、MT 失败路径、调度层突破、固定开销优化、线程/活动率数据与当前结论。
- 2026-12-04 详细版：补充完整数据表、17 条 review 记录、CI 失败细节、代码落点、经验教训与复现命令。
- 2026-12-04 修正：50% 活动率 both16 数据无效（坏构建，无插桩）；重新测量后 both16=81.4ms、相对 off16 2.17x，结论改为“线程最优值取决于活动率”。
- 2026-12-04 补充：写入同步开销分析结论（P1/P4/P3、固定同步成本模型）和动态超级节点调研结论（C1–C5、推荐顺序）。
- 2026-12-04 C1/C2：写入实现方式、对比数据与限制；分支 `experiment/sizing-c12`，commit `25d6c558f`。
- 2026-12-04 C3：写入两遍 profile 实现、g 选择公式与数据；分支 `experiment/sizing-c3`，commit `03db531f7`。
- 2026-12-04 C4：写入两级位图、运行时控制器与数据；分支 `experiment/sizing-c4`，commit `b5029c2e0`；并加入 C1–C4 汇总与建议。
- 2026-12-04 合并：C1+C2+C4 合并到 `experiment/sizing-combined`，commit `8debcc08f`；记录轻量对比数据。
- 2026-12-04 对比：新增第 15 节“与 GSIM 论文实现对比”，覆盖定位、功能矩阵、机制差异、性能坐标系与结论；同步更新分支表 HEAD 与进行中事项。
- 2026-12-04 NPC：新增 15.7 节，记录 ysyx-workbench NPC + microbench test 的三方对比；GSIM 5.03x，ACT-only 无插桩，hoist 慢 8.1%；香山因 GSIM OOM 中止。
- 2026-12-04 MT PR：`feature/activity-mt` 基于 #9474 rebase 完成，HEAD `69d1a52d7`；详细 PR 正文 `PR-mt-detailed.md`；#9474 覆盖率修复 `d1301d38e`。
- 2026-12-04 PR #9479：MT 版本已作为独立 PR 提交（当前 diff 包含 #9474，等 #9474 合并后 rebase 到 master）；正文 616 行，含完整设计、无分支比较数据、全部实验记录与限制。
- 2026-12-04 TEMP：为 RTLMeter 临时默认开启 `--opt-activity`（`f000e0d30`）；本地 1024 级链 5% 5.70x、100% 0.936x；RTLMeter 跑完后撤销。
- 2026-12-04 RTLMeter 本地：`BlackParrot:1x1:hello` 默认开启挂死 1858 s（off 0.045 s PASS），统计 45 supernodes / 42 seed / 3 register-gated / 0 tracked variables；TEMP 已 revert `e4fe41a72`；远程 run 在 execute 前取消。
- 2026-12-04 策略调整：#9474 关闭，代码保留；#9479 成为主性能分支，开始全面重构，目标对标 GSIM；gating 挂死修复转入 #9479。
- 2026-12-05 #9479 里程碑：gating 挂死修复（`97efba405`）+ NBA input-gating MVP（`7c21c7b20`）；RTLMeter BB hello +8–9%，HammerBlade -13%；下一步自适应 + V3Dfg。
- 2026-12-05 #9479 第二轮：adaptive gate（`f19dd8358` / `27772336a`）；BB hello +2.2%、BB dhry +1.5%、HB +2.5%、VeeR 持平；OrderGraph 图级原型失败已回退；下一步语句级 CFG/DFG + Kernighan。
- 2026-12-05 #9479 第三轮：`819dcad2f` once-writer 修复；语句级分区/位级拆分无增量已回退；当前性能持平；下一轮 P1 MT dispatch 剪枝。
- 2026-12-05 #9479 第四轮：P1 MT dispatch 剪枝 `0722e45d5` / `38d083df7`；10%/8T -44.1%、10%/16T -49.0%；真实 RTLMeter compact 活动位为 0 暂未受益；下一步非 compact MTask 活动位。
- 2026-12-05 #9479 第五轮：非 compact MTask 谓词 `f481424b0`；合成 P1 -46.3%/-50.9%；真实 RTLMeter 谓词 0（always-active prologue）；下一步处理 `__Vdly__`/prologue。
- 2026-12-05 #9479 第六轮：真实 RTL prologue 只读分析；BB/HB/VeeR candidates 3/2/0，stripped 0；无可安全 predicate 剥离；下一步 V3Order/V3ExecGraph 拆分。
- 2026-12-05 #9479 第七轮：MTask split 设计评审；需分区器/ExecGraph 级改动，当前候选无可安全剪枝 body；无代码修改；下一步 reset 慢路径。
- 2026-12-05 #9479 第八轮：reset 慢路径设计评审；需改 reset/NBA 优先级与调度语义，不是局部优化；无代码修改；下一步 P4/P3。
- 2026-12-05 #9479 第九轮：P4 私有 seen/owner 布局；16T 合成 case 慢 2.4–3.8%，已回退；下一步 P3。
- 2026-12-05 #9479 第十轮：P3 设计评审；非 compact 位图多写者，缺少 owner/edge 排序元数据，未写代码；旧实验 worktree/分支已归档并清理。
- 2026-12-05 B 方案：图级外提原型 `96c734312` / `6e0c73da7`；NBA RHS 仅占总图约 1.4%，BB cmark -2.8%、VeeR cmark -0.7%；已停止，下一轮扩展到组合逻辑。
- 2026-12-05 B 第二轮：`4465bf0ab` 组合云外提；成本分解 `_nba_comb` 38%/37%、`_act_comb` 3%/22%；整块 marking 安全子集太小，BB -2.6~-3.4%、VeeR +1.6%；停止；下一步 V3Dfg FF-boundary cone。
- 2026-12-05 B 第三轮：FF-boundary cone 分组；BB +1.1%、VeeR -3.3%，整 cone 仍太粗；停止。论文校准：7.34x/19.94x 非通用倍数（SPEC 3.72x），GSIM 最大收益是 supernode 检查摊薄而 Verilator 已有块级摊薄；下一步先测输入变化率，再考虑 reset 慢路径/bit-level，sub-cone 最后。
- 2026-12-05 GSIM 性能攻坚最终结论：merge path closed。W1 测量/W2 supernode/W3 bit-level/W4 reset/W6 XiangShan mini 全部完成；无真实 >2x、无安全 >5% cmark；XiangShan cone -6.5%，覆盖率仅 0.07–0.26%。WIP 默认关闭保留 branch，不合并、不发 PR。
- 2026-12-05 Stage 1/2：flat primitive-op IR 0.64x；EIR 表达式树 + fusion 到 5.924 s / 2.15x Verilator（PGO 4.344 s / 2.96x），correctness bit-identical；master `793067e`，代码冻结 `129fcea`。剩余 GSIM 4.45x 差距，Stage 3 针对 active work。
- 2026-12-05 Stage 3：gate 未达，稳定 2.132x（6.144 s）；sub-cone A −17.8% 但 wall +80.7%，代数缩减 A −8.44% 但 wall +4.07%，构建 ≤1%，按需输出 0.022% A。A 不是 wall 代理；单线程现有 execution model 到顶。
- 2026-12-05 Stage 4：maskor branchless 激活 1.114x，完整 NPC 5.2517 s / **2.397x** Verilator；S4-A reset 上界 ~2% no-go、S4-C 0.146% A no-go、S4-D −0.15% no-go。master `b033698`。
- 2026-12-05 Stage 4b：maskor 翻默认 + g192；两 image 验证（1.14x / 累计 1.16–1.19x）；commit-maskor 回退（0.80x）；最终 **5.024 s / 2.540x** Verilator。master `7970ffd`。
- 2026-12-05 P6：clang 23 `-O3` 比 GCC 快 9.49%，4.583 s / **2.787x**；GCC PGO 4.460 s / 2.885x。布局/字段/大页/预取/热重排全部无效。master `fd66455`。
- 2026-12-06 P7：lazy-pre + commit-changed（582.8 dirty reg -> 24.1 候选），累计 1.2122x；clang+P7 **3.9015 s / 3.27x**，GCC PGO **2.9758 s / 4.29x（0.957x GSIM）**。master `defbe40`。
- 2026-12-06 P7 默认化 + clang：**3.8873 s / 3.282x**（累计 1.2757x，第二 image 1.0674x，`.text` -27.5%）；GCC PGO 2.976 s / 4.29x。master `597f6ac`。
- 2026-12-06 P5：Verilator-clang 公平基线 10.01 s；release clang 3.90 s（2.565x）、PGO 2.995 s（3.342x vs V-clang）；三个 image 一致（2.50–2.61x / 3.24–3.51x）。master `d1eccde`。
- 2026-12-06 MT：负结果，T=2 最好 5.024 s（0.777x），atomic/bitmap 0.33–0.36x；分解 barrier 21.1%、work 18.6%、跨 slice 流量 59.8%；并行不成立。PGO 跨 image 泛化 26.7–28.7%，标 weak workload-specific。master `50eb191`。
- 2026-12-06 融合重扫/字段缓存：默认最优（b4f4 +0.11%）；chunk 字段集合 443 median，结构不可行；word48 +0.08% 噪声。单线程冻结 3.8873 s。master `2fa3411`。
- 2026-12-06 Release 定稿：clang 3.8809 s（3.239x V-GCC / 2.558x V-clang）、PGO 2.9688 s（4.234x / 3.344x / 0.952x GSIM）；三个 image 一致，全部 golden。master `18185f7`。
- 2026-12-06 MT 定稿：design-dependent；NPC T=2 同线程 1.94x 于 Verilator、1.40x 于 V4T；合成 32-bank T=4 2.85x、1536 级 4.02x。release opt-in `--threads N`。master `e06d445`。
- 2026-12-06 P8：clang PGO 实测 +31.3%（P6 记错），PGO+v3 **2.8703 s 追平 GSIM**；plain `-O3 -flto` 3.7841 s；活动批量/热组/字段压缩全负。 PGO 跨 image 32.7–36.9%，v3 为 ISA 基线、v2 可回退；最终 plain 3.784 s（GSIM 74.7%）、PGO 2.889 s（98.5%）。
- 2026-12-06 P9：小组+每组函数负结果；g48 A -36.8% 但 active groups 2.9x，prefix 0.688x；g192 fused+inline 是本 IR 最优。Release 最终 gate（master `3a1f501`）：plain 3.889 s（GSIM 0.742x）、PGO 2.927 s（0.986x）。
- 2026-12-06 P12/P16：mux 已惰性、可省 op 上限 2.3%；RepCut 复制便宜但 NPC 是活动波前，P=2 上限 1.19x，no-go。MT 结论闭合：NPC 不适合，可分区设计 2.85–4.02x。
- 2026-12-06 P13/P15：前端 DCE 后仅 +0.2%，EIR +36.9% 来自 fusion 重复；v2 推荐 V2-D（ungated + case/ext 折叠），E3 opt 语义 bug 需先修。P10b/P11/P14/P17 进行中。
- 2026-12-06 P15 M1：E3 id 冲突修复；ext-fold+case switch 使 F −14.05%、A −8.63%，但 wall 0.980x，G1 失败；ungated 探针 4.28x 慢，G2 不可达。v2 线停止，v1 默认不动。
- 2026-12-06 P11 BOLT：plain LTO 3.866 -> **3.040 s（1.270x，GSIM 93.0%）**，跨 image 1.26–1.28x；PGO+BOLT 0.890x 不叠加；release `--bolt` opt-in。master `f038679`。
- 2026-12-06 复盘：第 19 节重写为完整经验教训（有效路径、失败清单、方法论、重来方案、对外表述）；P17/P18/P19 进行中。
- 2026-12-06 P10：autotune 与 BOLT 不叠加（BOLT 后 +0.4%）；模型 top-1 0/2；flock 死锁修复；判定 negative，默认 g192。master `5e76080`。
- 2026-12-06 P14：`casefold` 消除 3,906 条 casez mux 链，F −37.1%、groups −34%，完整 NPC **+7.89%**、CoreMark5 +6.15%；待默认化 + BOLT/PGO 组合 gate（投影 plain+BOLT ~2.90 s、PGO ~2.71 s）。
- 2026-12-06 P19：设计套件 MT 矩阵；修正为 design-dependent，边界是 T=4 barrier 0.8µs；A 2.78x、B 2.20x、C 0.69x、D 2.23x、F 1.21x；RepCut B 中性、D +3%。分支 `p19 35bf421`。
- 2026-12-06 P14（g192，历史）：casefold gate 完成；PGO+casefold primary 2.780 s（GSIM 1.033x）、variant 3.157 s（1.017x）、coremark5 10.480 s（1.039x），区间均不重叠；BOLT 打平、plain 0.78x。p14 `e3f6540` 已合 master。
- 2026-12-06 P18：每步 27,244 指令、表达式 57.4%、L1i 2,642 miss/步；issue/fetch-bound；BOLT 1.245x 是唯一 ≥5% 杠杆；更正“op 占 13%”的误读。`66d063c`、`87448e0`。
- 2026-12-06 P17：XiangShan 1.05M ops **M2 通过**（404 B UART、293,571 cycles、FNV/sha 与 Verilator 相同）；根因是 0x10000000 的 DPI-C 启动 flash 未建模；`-O1` 455.1 s vs Verilator 83.6 s（5.45x 慢）。**M3 因容量压力停止**，M2 结果保留；`9f58f49`，未合 master。
- 2026-12-06 P21：GSIM Rocket 同一 RTL/binary，2M cycles；Verilator -O3 18.601 s、GSIM -O3 5.495 s、EIR 36.467 s（慢 1.96x/6.64x），且 EIR 内存写丢失、模型不正确。跨设计性能负结果；`e06a1b7`，未合 master。
- 2026-12-06 讨论：新增第 21 节“通用引擎重设计（讨论稿，未启动）”；当前 EIR 定位为 NPC 专用后端，通用路线需调度前图 IR + 特征决策 + fallback，先 2 周 spike。
- 2026-12-06 P14b：casefold 模型重扫出 g128/c4/maskor，再 +2.2%；同场 gate PGO 2.6588 s vs GSIM 2.8286 s（1.064x，区间不重叠），BOLT 2.7682 s（1.022x）；三图正确；已合 master `795c6b7`。

---

## 21. 下一阶段：通用引擎重设计（讨论稿，未启动）

> 状态：2026-12-06 讨论结论，未排期、未写代码。第 0/10 节的 NPC 结果仍是
> 当前唯一已成立的性能结论。

### 21.1 触发点

P21 Rocket 给出硬边界：

```text
同一份 Rocket RTL + microbench，2M cycles：
  Verilator -O3  18.601 s
  GSIM -O3        5.495 s
  EIR            36.467 s（慢 1.96x / 6.64x）
  且 EIR 内存写丢失，模型不正确
```

结论：当前 EIR 是“NPC 类设计的专用后端”，不是通用加速器。
Rocket 的 2x 慢不是调参问题，是 IR 层次与执行模型的问题。

### 21.2 “通用引擎”的定义

```text
1. 语义契约
   明确 SV 子集；每个构造有最小复现 + 差分测试
   不支持的构造在提取期明确报错，不静默丢语义

2. 性能契约
   任何支持的设计都正确
   最坏情况不明显慢于 Verilator（例如 >=0.8x）
   在适合的设计上明显快
   不承诺“每个设计都最快”

3. 扩展契约
   新 pass/新后端不改前端
   设计特定调优只能用通用参数/profile 表达
   核心代码里不出现设计名字
```

通用不等于“一个 pass 通吃”。正确形态是：

```text
基于设计特征的决策 + 多种执行策略 + 明确 fallback
```

### 21.3 目标架构

```text
前端
  Verilator / Surelog -> UHDM / MLIR / CIRCT

核心 IR（调度前）
  RTL 图：寄存器、组合、memory port、reset domain、side effect
  显式控制流区域
  位宽/符号/内存 mask 是一等公民

分析
  活动率、位级依赖、内存访问、控制复杂度、profile

规划
  选择执行策略：
    - 事件驱动
    - 表达式融合 + 活动位
    - 直线 codegen
    - 分区 MT
  不适合 -> 回退 Verilator

Codegen
  C++/LLVM
  PGO/BOLT/布局

验证
  RTLMeter + 随机差分 + 语义 conformance
```

### 21.4 保留 / 放弃

| 资产 | 处理 | 原因 |
|---|---|---|
| Verilator 前端接入 | 保留 | 已验证 |
| extractor / v1 IR | 保留并扩展 | 语义修复可复用 |
| masked SRAM 写、循环展开、DPI flash | 保留 | 真实缺口修复 |
| EIR builder/group/activity/codegen | 部分保留 | 作为 fast path/参考 |
| casefold | 保留为通用 pattern rewrite | 不再作为核心卖点 |
| g128/maskor/PGO/BOLT | 保留 | 构建侧/参数侧 |
| MT 分区 | 保留 | 可分区设计有效 |
| 测试/golden/bench/release | 保留 | 最有价值 |
| 调度后扁平 IR 作为唯一核心 | 放弃 | 通用性根源问题 |
| “一个 codegen 打天下” | 放弃 | 需要策略选择/fallback |

### 21.5 路线与 gate

**第 0 阶段：2 周 spike（未启动）**

```text
在 Verilator AST 上建最小调度前图 IR
只覆盖：组合、寄存器、单时钟、同步 memory
Rocket microbench：
  正确性先过（memory hash）
  性能 >= 1.3x Verilator
达不到 -> 停，不进入长期重写
```

**第 1 阶段：2–3 个月 MVP**

```text
NPC + Rocket + VeeR 三个设计
正确性 bit-identical
至少两个设计 >= Verilator，最坏 >=0.8x
一个通用活动/位级分析
一个 fallback
```

**第 2 阶段：6–12 个月**

```text
bit-level、内存感知、控制流区域、MT、PGO/BOLT
形成真正的通用引擎
```

### 21.6 必须有的差异化杠杆

否则重写只是“做出一个 GSIM”。候选：

```text
1. SV 前端：GSIM 吃 FIRRTL，我们吃 Verilator SV
2. MT：GSIM 单线程，可分区设计 2.2–2.8x
3. 自适应：按设计选择策略 + fallback
4. 布局/PGO/BOLT
5. 内存感知 gating（若 GSIM 未做透）
```

没有其中至少一条，不建议启动长期重写。

### 21.7 参考与复用（不抄 GSIM 代码）

```text
GSIM 仓库没有顶层 LICENSE，src 多数无 SPDX
只能参考论文/公开思路，clean-room 重实现

可直接复用/参考的开源轮子：
  Verilator（前端，LGPL/Artistic）
  CIRCT / MLIR（IR 基础设施，Apache-2.0 + LLVM 例外）
  Yosys RTLIL（ISC）
  Surelog / UHDM（Apache-2.0）
  LLVM / clang / BOLT / PGO
  RTLMeter（基准）
```

不需要自己造：parser、IR 容器、pass 框架、codegen 基础设施、benchmark。
需要自己造：SV 语义到图 IR 的桥、活动/位级/内存分析、差异化执行策略。

### 21.8 待决策

```text
1. “通用”是“正确 + 选择性加速”，还是“所有设计都最快”？
2. 能不能接受 Verilator fallback？
3. 时间/人力是否支持 6–12 个月，且先做 2 周 spike？
4. 差异化杠杆选哪一个作为第一优先级？
```

### 21.9 一句话

```text
当前 EIR 不是通用引擎，是一个在 NPC 上成立的专用后端。
要通用，必须换 IR 层次 + 设计特征决策 + fallback；
这不是从零开始，但也不是改一个 IR 文件。
```

