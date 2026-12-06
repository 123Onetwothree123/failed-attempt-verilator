# P9 report: 小组 + 每组一函数 vs g192 + 组内联

Date: 2026-12-06. Owner: P9 lead. Base: master `e06d445`
（P7 默认 lazy-pre/commit-changed + maskor + g192）。Worktree
`/home/abc/gsim-sv-proto-p9`，branch `p9`。

Status: **negative.** 每组一函数在 g192 上功能正确但慢 0.7%；g48/g64/g96
在该形态下仍然明显慢于 g192 inline（0.69x/0.86x/0.93x），且比同一分组
的 inline codegen 更慢。结论是 **H1（小组本身不划算）**，不是 H2
（内联代码膨胀）。当前 fused+inline 是本 IR 的最优形态，GSIM 式
20-50 ops + 每组一函数的路线在本 IR 上不成立。

## 1. 结论

1. **P9-A 正确性门通过。** `--group-func noinline` 的 g192 模型在 200k
   prefix 和 full NPC 上与默认模型 UART bit-identical（sha
   `1d40202d...` / `0a299bbf...`，good trap，1,510,403 cycles）。
2. **每组一函数本身接近中性。** g192 下 prefix 0.9972x、full
   0.993-0.996x，`.text` +5.4%，编译 CPU 反而低 16%。把 body 从 chunk
   拆成独立函数没有带来可测收益，但也没有严重损失。
3. **小组仍然输，而且不是内联造成的。** 同一 noinline 形态下：
   g48 0.688x、g64 0.864x、g96 0.925x、g128 0.970x、g192 0.990x
   （200k prefix，相对 g192 inline）。g48/g64/g96 的 inline codegen 也
   只有 0.791x/0.904x/0.929x，说明函数化并没有修复小组。
4. **机制是每组的固定开销，不是代码体积。** g48 的 A 从 21,549 降到
   13,624 ops/cycle（-36.8%），但 active groups 从 136.5 涨到 397.5/cycle
   （2.9x），每组平均只执行 34.3 ops（g192 是 157.9）。check/activate/
   dispatch 的固定成本超过了省下的 op 和 code layout 收益。
5. **判定：** 在当前 IR 上，“GSIM 式 20-50 ops 小组 + 每组一个函数”不能
   击败 g192 + 组内联。结束“靠缩小 group 粒度 + 函数化”的重设计讨论；
   若还要走 per-node 路线，必须改变执行模型（直接局部状态/无 field-change
   activation），而不是只改 codegen 打包方式。

## 2. P9-A：g192 每组一函数对照

`gen/eir/codegen.py --group-func {off,inline,noinline,plain}`，默认 `off`。
`off` 的输出与 P7 默认模型逐字节一致（`model.cpp`/`model.h` cmp 通过）。
函数形态把每个非空 group 生成为 `uint8_t gN()`；body 内的同 word
activation 通过返回值 `f |= gN()` 回到 chunk，跨 word activation 仍直接写
`active_[]`，语义与 maskor 内联路径一致。

Prefix screen（200k，3 轮交错，core 15，同一轮内对比）：

| 形态 | prefix s | vs off | `.text` B | 编译 user s |
|---|---:|---:|---:|---:|
| **off（P7 默认）** | **0.5448** | **1.0000** | **1,071,733** | **13.522** |
| inline | 0.5467 | 0.9965 | 1,130,885 | 10.967 |
| **noinline** | **0.5463** | **0.9972** | **1,129,117** | **11.377** |
| plain | 0.5450 | 0.9996 | 1,132,157 | 11.390 |

Full NPC（3 轮交错，`wall/user <= 1.001`）：

| 形态 | full s | vs off | correctness |
|---|---:|---:|---|
| off | 3.9445 | 1.0000 | golden |
| **noinline** | **3.9712** | **0.9933** | **golden** |

`--group-func` 不影响活动传播、8-bit word、lazy-pre、commit-changed。
noinline g192 的 prefix/full UART 与默认完全相同，full 打印
`HIT GOOD TRAP at pc = 0x80003aa6, cycles = 1510403, instructions = 415168`。

## 3. P9-B：小组扫描

所有小组由同一冻结 EIR 重建：
`python3 -m gen.eir.group --eir out/eir/npc.eir.json --cap 35 --cap-ops N`
（N = 48/64/96/128；g192 用冻结 artifact，sha `2b112c92...`）。
A/G 由同一 groups 的 profile 构建跑 full NPC 得到（与 P7 的 g192 计数
一致：A 21,548.7 vs 21,549.8，G 266.0/136.5 相同）。

### 3.1 结构指标与每组一函数 wall

200k prefix 为 3 轮交错；`vs ref` = g192 inline / 该点。失败点没有进入
full NPC。

| cap | groups | C | A ops/cyc | G checked/cyc | G active/cyc | `.text` B | 编译 user s | prefix s | vs ref |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ref g192 inline | 795 | 24,553 | 21,548.7 | 266.0 | 136.5 | 1,071,733 | 13.522 | 0.5475 | 1.0000 |
| **g192 fn** | **795** | **24,553** | **21,548.7** | **266.0** | **136.5** | **1,129,117** | **11.377** | **0.5532** | **0.9895** |
| g128 fn | 1,217 | 25,951 | 18,812.5 | 373.0 | 181.4 | 1,195,469 | 11.889 | 0.5641 | 0.9704 |
| g96 fn | 1,670 | 26,697 | 17,771.4 | 465.7 | 228.1 | 1,244,697 | 12.581 | 0.5916 | 0.9254 |
| g64 fn | 2,498 | 28,291 | 14,873.4 | 598.3 | 290.5 | 1,343,205 | 12.877 | 0.6334 | 0.8643 |
| g48 fn | 3,967 | 28,933 | 13,624.0 | 790.3 | 397.5 | 1,473,333 | 13.476 | 0.7954 | 0.6883 |

### 3.2 同一分组的 inline codegen（对照 H2）

| cap | groups | `.text` B | 编译 user s | prefix s | vs ref |
|---:|---:|---:|---:|---:|---:|
| g192 off | 795 | 1,071,733 | 13.522 | 0.5475 | 1.0000 |
| g96 off | 1,670 | 1,148,517 | 14.402 | 0.5896 | 0.9285 |
| g64 off | 2,498 | 1,201,805 | 13.755 | 0.6059 | 0.9036 |
| g48 off | 3,967 | 1,262,653 | 13.404 | 0.6921 | 0.7910 |

同一分组下，每组一函数比 inline 更慢：g96 0.925 vs 0.929、g64 0.864 vs
0.904、g48 0.688 vs 0.791（200k）。函数化降低了编译 CPU 和 chunk 体积，
但 call/prologue 和返回值依赖抵消了所有收益。

### 3.3 函数属性

g48/g64/g96 额外生成 `inline` 和 `plain` 形态（200k，3 轮，同一
screen，ref 0.5473 s；g128 inline/plain 只在另一 screen 测过，故不列）：

| cap | inline | plain | noinline |
|---|---:|---:|---:|
| g48 | 0.7619 | 0.7612 | 0.6937 |
| g64 | 0.8823 | 0.8868 | 0.8617 |
| g96 | 0.9026 | 0.9195 | 0.9220 |
| g128 | — | — | 0.9686（主表 0.9704） |

没有任何属性组合接近 1.00；`inline`/`plain` 在 g48/g64 上明显好于
noinline，但仍比同分组 inline codegen 差。编译器没有把大 body 重新内联
回 chunk（`.text` 仍比 off 大），所以这不是“属性没选对”。

## 4. Full NPC

同一 3 轮交错 screen（`wall/user <= 1.001`，`all_ok=true`）：

| 模型 | full s | vs g192 inline | correctness |
|---|---:|---:|---|
| g192 inline (ref) | 3.9244 | 1.0000 | golden |
| g192 noinline | 3.9407 | 0.9959 | golden |
| g96 inline | 4.2116 | 0.9318 | golden |
| g64 inline | 4.3625 | 0.8996 | golden |

prefix 排名在 full 上保持；没有 >=1% 的候选，因此没有“赢家”full A/B。
所有跑过的 full 模型（g48 noinline、g64 inline、g96 plain、profile
g48-g192）UART 都是 `0a299bbf...`，good trap，cycle/instruction 数与
baseline 相同。

## 5. 为什么小组输

- g48 相对 g192：groups 5.0x，C +17.8%，A -36.8%，G_active +191%。
- 每组平均执行 op 数：g192 157.9，g128 103.7，g96 77.9，g64 51.2，
  g48 34.3。
- 每 step 的固定工作包括 word check、bit test、group 进入/退出、
  field-change activation。小组把这些成本按 group 数摊薄的能力更差；
  g48 的 397.5 active groups/cycle 已经超过 g192 的 136.5 的 2.9 倍。
- 每组一函数再加 call/ret、prologue/epilogue 和返回值依赖，固定成本
  进一步上升。g192 上这部分只值 -0.4~-0.7%，到 g48 上函数形态比同分组
  inline 再慢 13%（0.688 vs 0.791）。
- `.text` 也不是 H2 的证据：小组即使全内联也更大（g64 off 1.202 MB vs
  g192 1.072 MB），因为 group 数和 activation 代码增加；函数化只会更大。
  因而“内联进大函数导致代码膨胀/布局退化”不是小组变慢的原因。

## 6. 判定与后续

- **H2 rejected.** 把 group body 拆成每组一个函数没有让任何小组变快。
- **H1 confirmed.** 在本 IR 的 field/activation 执行模型下，20-50 ops
  小组的每 group 固定开销超过省下的 op。
- **Decision.** 停止“缩小 group + 函数化”方向；当前 fused+inline
  （g192，P7 默认）是该 IR 的最优打包方式。若要继续追 GSIM 粒度，必须
  做 per-node 执行模型（组内值用局部变量/寄存器文件，去掉每个 field
  的 change test 和 group 表扫描），那是新 IR/新 codegen，不是本实验的
  函数边界调整。

## 7. 代码、产物、复现

代码：
- `gen/eir/codegen.py`：新增 `--group-func {off,inline,noinline,plain}`，
  默认 `off` 且输出与 P7 默认逐字节一致；限制为单线程、chain dispatch、
  无 field cache、无 profile。
- `bench/p9_screen.py`：P9 的多模型交错 prefix/full screen。

产物（均在 worktree `/home/abc/gsim-sv-proto-p9`）：
- `out/p9/groups/npc.groups.g{48,64,96,128,192}.json`
  （同份提交在 `bench/results/p9/groups/`）
- `out/p9/g{N}/{off,nofunc,inline,plain,prof}/`：模型、二进制、日志
- `bench/results/p9/profile/g{N}.full.log`：A/G 原始 profile 输出
- `bench/results/p9/{g192-form,sweep-nofunc,sweep-forms,sweep-off,final-prefix,final-forms,full-g192,full-small,final-full}/`
  与 `bench/results/p9/compile.json`

复现：

```sh
python3 -m gen.eir.group --eir out/eir/npc.eir.json \
    --out out/p9/groups/npc.groups.g64.json --cap 35 --cap-ops 64
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/p9/groups/npc.groups.g64.json --cap 64 \
    --out out/p9/g64/nofunc --dirty-regs --group-func noinline
clang++ -O3 -std=c++17 -I out/p9/g64/nofunc \
    out/p9/g64/nofunc/model.cpp bench/npc_main.cpp -o out/p9/g64/nofunc/npc
python3 bench/p9_screen.py --models ref=out/p9/g192/off,g64fn=out/p9/g64/nofunc \
    --baseline ref --rounds 3 --cycles 200000 --out bench/results/p9/check
```

## 8. 资源与合规

- 所有 build 在 `flock /home/abc/gsim-probe/build.lock` 下，clang `-O3`；
  没有并行大规模构建。
- 所有计时在 `flock /home/abc/gsim-probe/bench.lock` 下，`taskset -c 15`；
  每个 screen 的 `ratio_max <= 1.004`，`isolated=true`，`all_ok=true`。
- `free -g` 全程 available >= 13 GB；构建/产物在 `/home`。
- 未修改 Verilator、未发 PR、未改 upstream；生成代码无逻辑注释。
