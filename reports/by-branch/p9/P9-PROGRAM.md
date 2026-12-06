# P9 program: GSIM 式小组 + 每组一函数能否击败 g192 + 组内联

Date: 2026-12-06. Owner: P9 lead. Base: master `e06d445`
（P7 默认 lazy-pre/commit-changed + maskor + g192）。Worktree
`/home/abc/gsim-sv-proto-p9`，branch `p9`。

Status: program definition + P9-A 实现/对拍。

## 1. 问题

当前 codegen 把每个 group body 内联进 32 组一个 settle chunk（默认
chunk = 4 words × 8 groups）。Stage 4b 的 gsize 扫描（g64/g96 更慢，
g192 最优）是在这个 codegen 下做的。已有的 g64/g96 负结果因此不能区分：

- H1：20-50 ops 小组本身不划算（check/activation 开销 > 省下的 op）；或
- H2：小组输在“内联进大函数”带来的代码膨胀/布局退化。

P9 固定 IR、maskor、P7 lazy-pre/commit-changed，只改变 group body 的
生成形态：每个 group 独立成函数，chunk 只做
`if (f & bit) { gN(); }`，用独立函数把 body 从 chunk 中隔开。然后重扫
g48/g64/g96/g128/g192。

- 若小组在“每组一函数”下 >= g192 inline：GSIM 粒度在本 IR 上可行，
  值得做 per-node 重设计；
- 若仍更慢：当前 fused+inline 是本 IR 的最优形态，结束重设计讨论。

## 2. 固定条件

- 输入冻结：`out/eir/npc.eir.json` sha `6da3283d...`；
  g192 groups sha `2b112c92...`。
- 所有小组由同一 EIR 重建：
  `python3 -m gen.eir.group --eir out/eir/npc.eir.json --cap 35 --cap-ops N`
  （N = 48/64/96/128/192）。
- 主 workload：full NPC `microbench-riscv64gc-npc.bin`，1,510,403 cycles，
  UART 513 B sha `0a299bbf...`，halt PC `0x80003aa6`。
- 快筛：200k prefix，UART sha `1d40202d...`，3 轮交错，core 15。
- 编译器：clang 23 `-O3 -std=c++17`，plain（PGO/LTO 不在本实验内）。
- correctness：每个点 200k prefix + 赢家 full UART bit-identical。
- build：`-j2` + `flock /home/abc/gsim-probe/build.lock`。
- 计时：`flock /home/abc/gsim-probe/bench.lock -c 'taskset -c 15 ...'`；
  `pgrep` 确认无同核负载；`wall/user >= 1.15` 丢弃。
- `free -g` available < 6GB 停；构建输出放 `/home`，及时清理。
- 零逻辑注释；不考虑 upstream/PR。

## 3. P9-A：每组一函数 codegen

新增 `gen/eir/codegen.py --group-func {off,inline,noinline,plain}`，
默认 `off`（输出与当前默认逐字节一致）。

- `off`：现状，body 内联进 settle chunk。
- 其它：每个非空 group 生成 `GsimModel::gN()`，定义放在 chunk 函数之前；
  chunk 的 word dispatch 变成 `if (f & 0x01) gN();`。
  - `inline`：`inline void gN()`
  - `noinline`：`__attribute__((noinline)) void gN()`
  - `plain`：普通成员函数
- 保留：maskor 活动传播、8-bit active word、P7 lazy-pre/commit-changed。
- 限制：暂只支持 `threads=1`、`dispatch=chain`、`field-cache=off`；
  profile/pass-profile 不支持（A/G 用未改动的 profile 构建测量）。
- g192 门：`--group-func noinline` 与默认 g192 在 200k prefix 和 full NPC
  上 UART bit-identical，否则先修正确性。

P9-A 对照记录：wall、`.text`、模型源大小、编译 CPU、RSS。

## 4. P9-B：小组扫描

在 P9-A 选定形态下扫 g48/g64/g96/g128/g192，与 g192 现有 inline 版对比：

1. 200k prefix 快筛 3 轮（所有点 + g192 inline 基线）；
2. 比 g192 inline 快 >= 1% 的点进 full NPC + 3 轮 A/B；
3. 记录 group 数、跨组边 C、A ops/cycle、G checked/active、`.text`、
   编译时间、prefix/full wall。

A/C/G 用同一 groups artifact 的 profile 构建（`--profile` + 
`npc_main.cpp` 的 `GSIM_PROFILE`）测量；C 取 groups artifact 的
`stats.cut_edges`，A/G 取 profile 输出。

## 5. 判定与停止

- P9-A 不正确 -> 停在该点修正确性，不进入扫描。
- 每个扫描点只跑 200k prefix；完整 NPC 只跑 >=1% 的赢家。
- 时间盒 3 天；无 >=1% 改善就写负结果，并明确是 H1 还是 H2。
- 最终报告：P9-A 对照、扫描表、赢家 full NPC、判定、分支/commit。

## 6. 产出

- `P9-PROGRAM.md`（本文件）
- `P9-REPORT.md`（最终）
- `out/p9/`：groups、模型、二进制、raw A/B json
- `STATUS.md`：实时里程碑
