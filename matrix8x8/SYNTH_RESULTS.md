# 综合结果记录（Yosys 可综合性 / 锁存器检查 / 单元数）

## 工具与命令

- 本地核对版本：Yosys 0.23、Icarus Verilog 11.0（容器内为 Debian bookworm 仓库版本）
- 命令：`yosys -s synth/synth.ys`
- 流程：`read_verilog` → `synth -top matrix_scan -flatten -noabc`
  → `check -assert` → `select -assert-count 0`（三类锁存器单元）→ `stat` → `write_json`
- 说明：`-noabc` 仅跳过工艺无关的 ABC 门级优化，不影响可综合性与锁存器判定；
  ABC 不参与本检查。

## 结论

- `check -assert`：**Found and reported 0 problems**（无锁存器、无 tri-state、无多驱动）。
- 锁存器断言：`$dlatch`、`$_DLATCH_P_`、`$_DLATCH_N_` 计数均为 0，断言通过。
- 全部时序单元均为 DFF 系列（同步置位/使能触发器），**无任何锁存器**。
- 设计可综合，参数化（ROW_N/COL_N/STBY_DIV/IDLE_ROUNDS），无三态、
  无进程残留（processes=0）。
- 待机控制（槽相位/过渡拍计数/全松轮计数/唤醒历史）全部综合为同步时序逻辑。

## 单元统计（综合后、扁平化网表）

| 指标 | 数值 |
|---|---|
| 总单元数 Number of cells | **5960** |
| 触发器 DFF 系列合计 | **524** |
| 线网数 Number of wires | 4551（6499 wire bits） |
| 存储单元 memories | 0 |
| 进程 processes | 0 |

分单元类型：

| 单元 | 数量 | 单元 | 数量 |
|---|---|---|---|
| `$_AND_` | 1984 | `$_NOT_` | 92 |
| `$_OR_` | 3187 | `$_XOR_` | 36 |
| `$_MUX_` | 137 | `$_SDFF_PN0_` | 1 |
| `$_SDFF_PN1_` | 1 | `$_SDFFCE_PN0P_` | 56 |
| `$_SDFFE_PN0P_` | 387 | `$_SDFFE_PP0P_` | 71 |
| `$_SDFF_PP0_` | 8 | | |

> 组合逻辑规模较大（约 5.4k 门）主要来自鬼键判定对全部
> C(8,2)·C(8,2)=784 个 2×2 矩形的并行枚举，以及 64 位位图的逐键选择逻辑；
> 这是单拍完成整轮歧义判定所需的并行硬件代价。
> 待机控制（槽相位机、全松轮计数、唤醒历史 `prev_unambig` 64 位、
> 过渡拍控制）新增约 0.5k 单元与 135 个触发器（相对无待机版本
> 5447 单元 / 389 触发器）。
> 原始完整日志在构建时生成于 `build/yosys_log.txt` 与 `reports/synth_report.txt`
> （后者为构建产物，默认不入库）。
