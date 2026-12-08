# 8×8 无二极管按键矩阵扫描模块（鬼键歧义处理）

单时钟、可综合 Verilog 的 8×8 矩阵扫描与鬼键（ghost key）歧义处理工程，
含 Icarus Verilog 仿真、Python 独立参考模型对照、Yosys 综合检查与 Flask 试跑页，
整套环境可用 Docker Compose 一键启动。

## 目录结构

```
matrix8x8/
├── rtl/matrix_scan.v          # 扫描+鬼键判定 RTL(参数化, 无锁存器)
├── sim/
│   ├── tb_matrix_scan.v       # testbench: 读逐拍激励, 出 JSONL trace
│   └── run_sim.sh             # 编译+运行
├── tools/
│   ├── refmodel.py            # Python 独立参考模型 + trace 逐拍比对
│   ├── gen_random.py          # 随机回归激励生成(含 2x2 鬼键构型)
│   └── selftest.sh            # 一键自测(演示/随机/复位/综合)
├── synth/synth.ys             # Yosys: synth + check -assert + stat
├── demos/
│   ├── gen_demo.py            # 连续扫描演示激励生成
│   ├── demo_continuous.stim   # 8 轮连续扫描激励(生成物)
│   └── demo_continuous.desc
├── web/                       # Flask 试跑页
│   ├── app.py
│   └── templates/
├── Dockerfile
└── docker-compose.yml
```

## 功能规格与实现对应

| 规格 | 实现 |
|---|---|
| 单时钟每拍采一行，连续扫描 | `row_idx` 每拍推进，`row_drive` 独热，下降沿备稳 `col_n`、上升沿锁存 |
| 复位丢弃未输出轮次、清空确认状态、从第一行重扫 | 同步复位 `rst_n`：计数器/`held_state`/输出寄存器全清零，`row_drive` 回 row0 |
| 任意两行两列四交点全按下 → 四键歧义 | 组合逻辑枚举全部 C(8,2)·C(8,2)=784 个矩形，生成 `ghost_map` |
| 歧义键沿用各自上次确认状态，其余按本轮读数更新 | `confirmed_next = (raw & ~ghost) | (held & ghost)`，每轮更新 `held_state` |
| 末行采完后 8 拍内输出，每轮一次 | 末行采样的下一拍打一拍 `frame_valid`（latency=1 拍），`frame_id` 从 1 递增 |
| 输出确认键位 + 歧义位图 | `keys_confirmed[63:0]`、`keys_ambiguous[63:0]`，位 i = 行 i/8 列 i%8 |
| 可综合、无锁存器 | 时序逻辑全同步；组合块全部带默认赋值；Yosys `check -assert` 验证 |

列输入 `col_n` 低有效（按下为 0），RTL 内部统一转为高有效处理。

**位图位序约定（RTL / 参考模型 / 网页三方一致）**：键 (r,c) 对应
`keys_confirmed`/`keys_ambiguous` 的逻辑 bit `r*8+c`（r、c 均从 0 起）；
因此 bit0=r0c0、bit63=r7c7，`%b` 字符串从左到右为 r7c7…r0c0，每行内 c7…c0。
列号即列总线位号：列 c 的按下状态取 `col_n[c]`（取反后）。

## 连续扫描演示（demos/demo_continuous.stim，8 轮）

1. 仅独立键 (r2,c3)
2. 加入 (r5,c6) 与 (r3,c0)；其中 (r3,c0) 随后进入歧义矩形，
   它在本轮已确认按下，用于展示歧义期“沿用上轮状态”
3. 矩形构型：真实键 (r0,c0)(r0,c4)(r3,c0)，无二极管使鬼键 (r3,c4) 也导通，
   列读数上 2×2 四交点全按下 → 四键歧义；(r3,c0) 沿用=按下，其余三角沿用=松开；
   矩形外独立键 (r2,c3)(r5,c6) 正常更新
4. 构型保持 → 四键仍歧义，确认状态继续沿用
5. 独立键 (r5,c6) 松开 → **歧义键状态不变，独立键正常松开**
6. 松开 (r0,c4)，矩形被打破 → **歧义解除，剩余真实键按本轮读数更新**
7. 全部松开
8. 新的无矩形组合 (r1,c1)(r4,c7)(r6,c2)，全部正常更新

## 本地运行（无需 Docker 时）

依赖：`iverilog`、`yosys`、`python3`（Flask 仅网页需要）。

```bash
./tools/selftest.sh                 # 全部自测
python3 demos/gen_demo.py           # 仅生成演示激励
bash sim/run_sim.sh demos/demo_continuous.stim build/demo
python3 tools/refmodel.py demos/demo_continuous.stim build/demo/trace.jsonl
yosys -s synth/synth.ys             # 综合检查, 报告见 build/yosys_log.txt
python3 web/app.py                  # 试跑页 http://localhost:8080
```

激励文件格式：每行一拍 `col_n`，2 位十六进制（低有效），`#` 注释，空行跳过；
8 拍为一轮。

## Docker Compose 启动

```bash
docker compose build     # 构建期自动跑完整自测
docker compose up        # http://localhost:8080
```

网页可直接编辑逐拍列读数、可选中途复位，提交后展示：
仿真器输出、逐拍采样表、每轮确认/歧义 8×8 位图、输出延迟与参考模型 PASS/FAIL；
另附 Yosys 综合检查页（单元统计 + 锁存器断言结果）。

## 验证方法与结果

- testbench 自检：`row_drive` 独热断言、`frame_id` 连续性断言（复位后重新从 1 计）。
- Python 参考模型（`tools/refmodel.py`）独立实现同一规格，逐拍对照采样行/列、
  帧拍数、latency（≤8）、确认键位与歧义位图，全部 PASS。
- 回归用例（`./tools/selftest.sh` 一键运行）：
  - 连续扫描演示 8 轮（鬼键出现 / 独立键松开 / 歧义解除）；
  - 固定种子随机激励 12 轮，随机植入完整 2×2 鬼键矩形；
  - 10 轮激励在第 27 拍插入同步复位，验证丢弃未输出轮次、状态清空、从 row0 重扫。
- 综合：Yosys `synth -flatten -noabc` 后 `check -assert` 与三类锁存器
  `select -assert-count 0`，**0 问题、0 锁存器**；总单元 5447、触发器 389，
  详见 [SYNTH_RESULTS.md](SYNTH_RESULTS.md)。

## 实现 / 验证 / 未完成 说明

**已实现**

- 单时钟 8×8 连续扫描，每拍一行、独热行驱动、列读数低有效输入。
- 同步复位：丢弃未输出轮次、清空确认/歧义/帧流水状态、行指针回 row0。
- 组合鬼键判定（784 个 2×2 矩形全枚举），歧义四键沿用上轮确认值，其余按本轮更新。
- 末行后 1 拍（满足 ≤8 拍）输出单拍 `frame_valid` 脉冲与轮次/确认/歧义位图，每轮一次。
- Icarus 仿真 + 独立 Python 参考模型逐拍比对、随机/复位回归、Yosys 无锁存器综合检查。
- Flask 试跑页（自定义逐拍激励、中途复位、采样/位图/输出拍数可视化、综合检查页）。
- 可直接 `docker compose up` 的容器化交付，构建期自动跑全套自测。

**已验证**

- 上述三组仿真回归与参考模型 100% 一致；网页三个入口（试跑/复位/综合）实测通过。
- 综合无锁存器、无三态、无多驱动；连续演示可观察到鬼键期独立键仍能松开、
  矩形打破后歧义解除并更新真实键位。

**未完成 / 已知边界**

- 未做具体 FPGA/ASIC 工艺映射与时序收敛（仅工艺无关综合与门级统计）。
- 鬼键判定为单拍全并行，组合面积较大（约 5k 单元）；如需降面积可改为多拍
  分块判定，但会改变“末行后 8 拍内输出”的时序预算，本工程未做该权衡。
- 本地沙箱无 Docker 守护进程，Docker 镜像未在本机实际构建；Dockerfile 内的
  每一步已用等价的本地工具链（Debian bookworm 同款 iverilog/yosys/python3-flask）
  逐项验证。

