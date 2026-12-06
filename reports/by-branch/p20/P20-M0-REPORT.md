# P20 M0 报告：原版 Rocket Core Verilog 生成与接口评估

- 日期：2026-12-06
- 工作区：`/home/abc/gsim-sv-proto-p20`（分支 `p20`，base `795c6b7`）
- 生成目录（不入库）：`/home/abc/rocket-gen`（从 ysyxSoC submodule 原样复制，未修改）
- 本轮范围：只生成 Verilog 并评估规模/接口，**未开始 EIR 提取**

## 1. 结论

- **生成成功**：`freechips.rocketchip.system.TestHarness` +
  `freechips.rocketchip.system.DefaultSmallConfig`（单 small Rocket core，RV64）。
- 产物 **244 个 `.sv`、244 个 module、179,693 行、24 MB**；
  Verilator 5.054 `--lint-only` 通过（0 warning）。
- `TestHarness` 顶层只有 `clock` / `reset` / `io_success` 三个端口：
  **没有 UART，也没有外露的 AXI 端口**。存储、MMIO、调试 DTM 都在 harness 内部。
- Rocket 自身**不包含 UART 设备**。ysyxSoC 的 UART 是外层 `APBUart16550`，
  地址 `0x1000_0000`（size `0x1000`），PLIC source 10；它不在这个 Rocket
  TestHarness 的地址空间里。
- 纯 Verilog 顶层**没有 `+loadmem`**：`.plusArgs` 只登记
  `tilelink_timeout` / `max_core_cycles`。程序加载要么走 fesvr/SimDTM（DPI，C++），
  要么在 M1 改 bootrom 复位向量并预载 `mem_33554432x64.Memory`。
- 主要未完成项：`mill 0.11.13` 引导包下载过慢（见 §7），因此这次用 ysyxSoC
  已编译好的同一份 rocket-chip 源码的 class（Chisel 7.0.0-M2）来 elaborate；
  build.sc 声明的 Chisel 5.1.0 官方 mill 路径没有跑到。RTL 源码未改动。

## 2. 生成命令与资源

官方目标（rocket-chip 根目录，需要 mill 0.11.x）：

```sh
mill -i 'emulator[freechips.rocketchip.system.TestHarness,freechips.rocketchip.system.DefaultSmallConfig].mfccompiler.compile'
```

关键确认：`mfccompiler.compile` **只调用 firtool**，不编译 C++ emulator；
C++ emulator 是 `emulator[...].verilator.elf`。`rocket-chip/Makefile` 的
`verilog` 目标也是走 `mfccompiler.compile`，所以名为 verilog 但不会编 C++。

本次实际执行（复现脚本 `scripts/p20/gen_rocket_verilog.sh`）：

```sh
# 1) elaborate -> .fir + .anno.json
java -Xmx8g -cp <ysyxSoC 预编译 classpath> \
  freechips.rocketchip.diplomacy.Main \
  --dir /home/abc/rocket-gen/build/elab \
  --top freechips.rocketchip.system.TestHarness \
  --config freechips.rocketchip.system.DefaultSmallConfig

# 2) firrtl -> split Verilog
firtool build/elab/TestHarness.fir \
  --annotation-file=build/elab/TestHarness.anno.json \
  --disable-annotation-unknown -O=debug --split-verilog \
  --preserve-values=named \
  --output-annotation-file=build/v/mfc.anno.json -o=build/v
```

| 阶段 | 时间 | 峰值 RSS | 备注 |
|---|---:|---:|---|
| elaborate（Java 17） | 6 s | ~750 MB | 1 条 ICache warning |
| firtool 1.105.0 | 5 s | ~262 MB | 24 MB Verilog |
| Verilator 5.054 lint | 9 s | 444 MB（elaboration 统计） | 0 warning/error |

注意：firtool 1.105 已移除 `-dedup`（默认开启 dedup）。build.sc 里给旧版
firtool 写的 `-dedup` 会直接报 `Unknown command line argument`；脚本里已去掉。

## 3. 产物规模

路径：`/home/abc/rocket-gen/build/v/`（`filelist.f` 244 项）

| 指标 | 数值 |
|---|---:|
| `.sv` 文件 / module 数 | 244 / 244 |
| 总行数 | 179,693 |
| 总大小 | 24 MB |
| `TestHarness.sv` | 469 行 |
| 最大 module | `TLDebugModuleInner` 29,745 行 |
| 次大 | `CSRFile` 11,096；`Rocket` 9,065；`DCache` 7,071 |

存储被 lowering 成 `mem_33554432x64.sv`：
`reg [63:0] Memory[0:33554431]`（256 MB），另有 MMIO 的 `mem_512x64`。
`SimDTM`、`plusarg_reader` 是 blackbox，需要额外带上
`src/main/resources/vsrc/*.v`；Verilator lint 时已加。

Verilator lint 结果：

```text
Verilator: Built from 986.936 MB sources in 249 modules
Walltime 6.994 s; allocated 444.035 MB
```

## 4. 顶层接口

### TestHarness（实际生成 top）

| 端口 | 方向 | 说明 |
|---|---|---|
| `clock` | input | 所有时钟域共用 |
| `reset` | input | 高有效 |
| `io_success` | output | `SimDTM.exit == 1` |

内部实例：`ExampleRocketSystem`、`SimAXIMem mem`、
`SimAXIMem_1 mmio_mem`、`SimDTM`（DPI `debug_tick`）。
因为 `Debug.connectDebug` 用的是 SimDTM/DPI，TestHarness **没有外露 DMI/JTAG 引脚**。
纯 Verilog 仿真器如果不实现 SimDTM 的 DPI，就无法用官方 emulator 流程加载程序。

### 内部 ExampleRocketSystem 实例接口（可作为 M1 wrapper 参考）

`build/v/ExampleRocketSystem.sv` 是 TestHarness 内部的 SoC module，边界已经
是具体 reset，端口组如下：

| 组 | 位宽/数量 | 说明 |
|---|---|---|
| `io_aggregator_0..5_clock/reset` | 6 组 | sbus/pbus/cbus/fbus/mbus/debug 等时钟域；TestHarness 全部接同一 `clock/reset` |
| `mem_axi4_0_*` | addr 32, data 64, id 4 | 外部 DRAM，`0x8000_0000` 起 256 MB |
| `mmio_axi4_0_*` | addr 31, data 64, id 4 | 外部 MMIO，`0x6000_0000` 起 512 MB |
| `l2_frontend_bus_axi4_0_*` | addr 32, data 64, id 8 | 外部 slave/前端总线口（TestHarness 里 tieoff） |
| `debug_clockeddmi_*` | addr 7, data 32, op 2 | DMI 调试口 |
| `debug_ndreset/dmactive/dmactiveAck` | 1 | 调试复位/活动握手 |
| `interrupts` | [1:0] | 2 个外部中断（TestHarness 里 tieoff） |

单独把 `ExampleRocketSystem` 作为 top 生成会失败：
firtool 报 `public module port must have concrete reset type`，因为
`io_clocks`（6 组 `Clock`/抽象 `Reset`）直接成为 public port。M1 需要写一个
小 wrapper：把 6 组 clock/reset 接成顶层 `clock/reset`，再导出 AXI/DMI/中断。

## 5. 地址映射（DefaultSmallConfig）

来自 elaboration 的 `memmap.json` / `.dts`：

| 基址 | 大小 | 属性 | 设备 |
|---|---:|---|---|
| `0x0000_0000` | 4 KB | ARWX | debug-controller（DMI，SBA） |
| `0x0000_3000` | 4 KB | ARWX | error-device |
| `0x0001_0000` | 64 KB | R-X | boot ROM（`bootrom.img`） |
| `0x0200_0000` | 64 KB | ARW- | CLINT |
| `0x0C00_0000` | 64 MB | ARW- | PLIC（`riscv,ndev = 2`） |
| `0x6000_0000` | 512 MB | RWX | mmio-port-axi4（harness 内只挂 4 KB RAM） |
| `0x8000_0000` | 256 MB | RWXC | memory（`mem_33554432x64`） |

- CPU：`rv64imaczicsr_zifencei_zihpm_xrocket`，1 hart，timebase 1 MHz。
- 外部中断只有 2 个，`TestHarness` 里调用 `dut.tieOffInterrupts()`。
- **UART：无**。ysyxSoC 侧才是 `0x1000_0000`/4 KB 的 `APBUart16550`，
  且它接在 ysyxSoC 自己的总线上，不经过 Rocket 的 `0x6000_0000` MMIO 口。
  若 P20 要跑依赖 0x1000_0000 的裸机程序，M1 必须做 UART wrapper 或改
  MMIO 窗口/地址译码。

## 6. 能否加载最小 RISC-V 程序

结论：**可以，但纯 Verilog 路径需要 M1 的一处小改动；本轮只确认路径，没写 hello。**

事实依据：

1. `bootrom/bootrom.img`（128 B）链接在 `0x10000`：
   - `_start` = `0x10000`：`li s0, 0x80000000; jr s0`，即直接跳到 DRAM。
   - `_hang` = `0x10040`：`wfi` 死循环。
   - `BootROMParams.hang = 0x10040` 被用作**上电复位向量**。
2. 因此上电后 core 先停在 `0x10040`，正常流程由调试器/fesvr 把 PC 设到
   `0x10000`，再跳到 `0x80000000`。
3. 生成的 Verilog 顶层没有 loadmem：
   `DefaultSmallConfig.plusArgs` 只允许 `tilelink_timeout`、`max_core_cycles`。
   官方 emulator 的 ELF 加载是 libfesvr 通过 `SimDTM`（DPI `debug_tick`）
   经 DMI 写内存/设 PC，属于 C++ 侧，不是 Verilog 行为。
4. `mem_33554432x64.sv` 是普通 `reg [63:0] Memory[0:33554431]`，
   可以用 `initial $readmemh(...)` 预载。

M1 两条可行路线（二选一）：

- **A（推荐，纯 RTL）**：把复位向量改到 `0x10000`（或改 bootrom 使
  `_start` 即入口），把 ELF 的 LOAD 段用 `$readmemh` 预载到 `Memory` 的
  `0x8000_0000` 偏移；不需要 DMI/fesvr。
- **B（官方流程）**：保留 DMI，补一个 DTM/DMI 主机模型（或在 gsim 中实现
  `debug_tick` DPI），用 fesvr 加载 ELF；工作量明显更大。

另：256 MB 的 `Memory` 对 EIR/gsim 可能偏大，M1 可考虑
`WithExtMemSize(64 MB)` 或稀疏内存模型。

## 7. 阻塞点与最小下一步

1. **mill 引导包下载慢（本轮唯一环境阻塞）**
   - `build.sc` 是 mill 0.11.x 语法；系统 `mill` 是 1.4.0，不能直接用。
   - 从 GitHub 下载 `0.11.13-assembly` 约 6 分钟只到 13 MB，已终止。
   - 绕过方式：直接复用 ysyxSoC `out/rocketchip/**/compile.dest/classes`
     （同一份未修改的 rocket-chip 源码，ysyxSoC 用 Chisel 7.0.0-M2 编译）。
   - 影响：生成 RTL 的语义/结构与源码一致，但**没有验证 build.sc 声明的
     Chisel 5.1.0 工具链**。若需要“官方 5.1.0 产物”，最小下一步是装好
     mill 0.11.13 后跑 §2 的命令，再对比 module/行数。
2. **TestHarness 不是可集成的 SoC 顶层**：只有 clock/reset/success，
   DTM 是 DPI blackbox。M1 需要 wrapper 导出 AXI/DMI，或改用
   `ExampleRocketSystem` + 时钟 wrapper。
3. **没有 UART**：需在 wrapper 增加 16550（映射到 `0x1000_0000`），
   或明确 P20 第一版不跑 UART 程序。
4. **程序加载**：按 §6-A 做复位向量 + `$readmemh` 预载，是成本最低的路径。
5. EIR 提取按任务要求**尚未开始**；生成的 244 个 module 可直接作为输入。

## 8. 复现

```sh
# 本机已验证（约 20 秒，含 244 个 .sv）
OUT=/tmp/opencode/rocket-check \
  /home/abc/gsim-sv-proto-p20/scripts/p20/gen_rocket_verilog.sh
```

脚本默认值：`ROCKET_SRC=/home/abc/rocket-gen`、
`YSYX_SOC=/home/abc/ysyx-workbench/ysyxSoC`、`OUT=$ROCKET_SRC/build`、
`TOP=freechips.rocketchip.system.TestHarness`、
`CONFIG=freechips.rocketchip.system.DefaultSmallConfig`。
