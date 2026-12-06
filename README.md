# 失败的尝试 Verilator / Failed Attempt: Verilator EIR Backend

这是一个在 Verilator 前端之上构建高性能 SystemVerilog 仿真后端的实验归档。

它不是一个通用加速器，也不是一个可用的产品。仓库保留的是完整实验记录、
关键源码、负结果和最终边界。

## 最终结果

### NPC（唯一成立的结果）

```text
EIR PGO g128      2.6588 s
GSIM              2.8286 s      EIR 快 6.4%（同场 5 轮，区间不重叠）
EIR BOLT g128     2.7682 s      EIR 快 2.2%
EIR plain g128    3.4900 s      慢于 GSIM
```

三个 image（microbench / variant 4x / CoreMark5）全部 bit-identical。
对 Verilator-clang 约 3.7x，对 Verilator-GCC 约 4.7x。

### Rocket（跨设计负结果）

同一份 GSIM Rocket RTL、同一个 `microbench-rocket.bin`、2,000,000 cycles：

| 配置 | sim 时间 | wall |
|---|---:|---:|
| Verilator -O1 | 17.453 s | 18.340 s |
| Verilator -O3 | 17.621 s | 18.601 s |
| GSIM -O1 | 2.273 s | 5.526 s |
| GSIM -O3 | 2.235 s | 5.495 s |
| EIR -O1 | 36.467 s | 36.467 s |

EIR 比 Verilator 慢约 2x、比 GSIM 慢 6.6x（wall），而且模型不正确：
masked/partial memory write 被丢弃，256 MiB 内存数组从不被写。

### XiangShan（正确性通过，性能失败）

```text
M2：404 B UART、293,571 cycles、FNV/sha 与 Verilator 一致
-O1：455.1 s，Verilator 83.6 s，慢 5.45x
M3：因 1.05M ops / 86.7 MB 单 TU / 8.96 GB 峰值停止
```

## 结论

```text
NPC：EIR 的表达式融合 + casefold + g128/maskor + PGO/BOLT 确实有效
Rocket/XiangShan：后调度扁平 IR + 组级活动位不是通用执行模型
```

当前架构的问题不是“再调参”：

- IR 在 Verilator 调度之后，控制/内存结构已经 lowering
- 优化目标是 op 数量/表达式树，而真实瓶颈常在控制、内存、issue/fetch
- 语义覆盖按 NPC 长出来，masked write / async reset / `$write` 会丢
- 一套 codegen 打天下，没有按设计特征选择策略或 fallback

## 仓库内容

```text
REPORT.md                完整实验记录（约 3,000 行，含数字口径/负结果/复盘）
P17-REPORT.md            XiangShan 移植 + M2 bit-identical + M3 停止
P17-M2-DIAGNOSIS.md      XiangShan 前端启动 flash 根因
P18-REPORT.md            固定成本分解（issue/fetch bound）
P19-REPORT.md            MT / RepCut 设计套件矩阵
P20-M0-REPORT.md         原版 Rocket TestHarness 生成
P21-REPORT.md            Rocket 三方对比 + EIR 负结果
RELEASE.md               NPC 发布配置与数字
gen/ ir/ release/ tests/ EIR 提取、建模、codegen、发布脚本
out/                     当前 NPC 模型（EIR + g128 groups），历史产物已裁剪
reports/                 49 个分支的报告/状态/程序文档汇总
```

## 全量分支归档

完整历史与 49 个实验分支在另一个仓库：

https://github.com/123Onetwothree123/failed-attempt-verilator-archive

当前仓库保留干净的单提交归档；所有分支的报告汇总在 `reports/by-branch/`，
索引见 `reports/INDEX.md`。

## 复现

NPC release 的构建入口是 `release/build.sh`；`RELEASE.md` 记录了
plain / BOLT / PGO 的编译参数和 gate 数字。

Rocket 对比的基线脚本和完整日志来自实验工作区，未包含第三方 RTL/二进制；
`P21-REPORT.md` 记录了输入、命令和结果。

## 第三方与许可

- 本仓库不包含 GSIM 的源码、RTL 或二进制。
- GSIM 仅作为论文/设计思路参考和性能基线；其仓库没有顶层 LICENSE，
  因此没有复制其代码。
- RTLMeter 设计、Rocket RTL、AM microbench 镜像等第三方材料未随仓库分发；
  请从各自上游获取并遵守其许可证。
- 本仓库代码目前没有附加开源许可证；如需复用，请先补充明确的许可证。
