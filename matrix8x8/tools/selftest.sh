#!/usr/bin/env bash
# 一键自测: 编译/仿真/参考模型对照(连续扫描演示 + 首键唤醒 + 单拍误报
# + 随机场景回归 + 中途复位回归) + Yosys 综合。
# 在工程根目录执行: ./tools/selftest.sh
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT_DIR"
BUILD=build
mkdir -p "$BUILD"

echo "== [1/9] 生成演示激励(连续扫描/首键唤醒/单拍误报) =="
python3 demos/gen_demo.py

echo "== [2/9] 连续扫描演示: Icarus 仿真 + 参考模型对照 =="
bash sim/run_sim.sh demos/demo_continuous.stim "$BUILD/demo"
python3 tools/refmodel.py demos/demo_continuous.stim "$BUILD/demo/trace.jsonl"

echo "== [3/9] 首键唤醒演示: 空闲进待机 -> 按键唤醒 -> 轮次接续 =="
bash sim/run_sim.sh demos/demo_firstkey.stim "$BUILD/firstkey"
python3 tools/refmodel.py demos/demo_firstkey.stim "$BUILD/firstkey/trace.jsonl"

echo "== [4/9] 单拍误报演示: 单拍列噪声不造成误唤醒 =="
bash sim/run_sim.sh demos/demo_noise.stim "$BUILD/noise"
python3 tools/refmodel.py demos/demo_noise.stim "$BUILD/noise/trace.jsonl"

echo "== [5/9] 随机场景回归(待机/唤醒/鬼键矩形/短按/噪声, 3 个种子) =="
for seed in 20261208 42 12345; do
    python3 -I tools/gen_random.py --beats 480 --seed "$seed" > "$BUILD/random_$seed.stim"
    bash sim/run_sim.sh "$BUILD/random_$seed.stim" "$BUILD/random_$seed"
    python3 tools/refmodel.py "$BUILD/random_$seed.stim" "$BUILD/random_$seed/trace.jsonl" | tail -1
done

echo "== [6/9] 中途复位回归(复位后从首行重扫, 轮次从 1 重计) =="
python3 -I tools/gen_random.py --beats 400 --seed 777 > "$BUILD/reset.stim"
bash sim/run_sim.sh "$BUILD/reset.stim" "$BUILD/reset" +RESET_AT=27
python3 tools/refmodel.py "$BUILD/reset.stim" "$BUILD/reset/trace.jsonl" --reset-at 27 | tail -1

echo "== [7/9] 待机中复位回归(待机段内插入复位) =="
python3 -I tools/gen_random.py --beats 400 --seed 99 > "$BUILD/reset_stby.stim"
bash sim/run_sim.sh "$BUILD/reset_stby.stim" "$BUILD/reset_stby" +RESET_AT=60
python3 tools/refmodel.py "$BUILD/reset_stby.stim" "$BUILD/reset_stby/trace.jsonl" --reset-at 60 | tail -1

echo "== [8/9] 唤醒边界: 按住跨两轮唤醒 / 仅一轮不唤醒 =="
python3 - <<'EOF'
import sys
sys.path.insert(0, "tools")
from scenario import format_stim
# 待机自拍 35 起, 轮 [35..66]/[67..98]/[99..130], r0 采于 35/67/99
open("build/edge_two.stim", "w").write(
    format_stim([(0, 0, 60, 110)], [], 200, title="按住跨两个待机轮 -> 唤醒"))
open("build/edge_one.stim", "w").write(
    format_stim([(0, 0, 60, 90)], [], 200, title="按住仅一个待机轮 -> 不唤醒"))
# 末拍(末行)即复位: 待发帧须被复位抑制
open("build/edge_tailreset.stim", "w").write(
    format_stim([(2, 3, 1, 0)], [], 16, reset_at=16,
                title="末拍末行即复位 -> 待发帧被抑制"))
EOF
bash sim/run_sim.sh "$BUILD/edge_two.stim" "$BUILD/edge_two"
python3 tools/refmodel.py "$BUILD/edge_two.stim" "$BUILD/edge_two/trace.jsonl" | tail -1
grep -q '"wake":1' "$BUILD/edge_two/trace.jsonl" || { echo "FAIL: 跨两轮未唤醒"; exit 1; }
bash sim/run_sim.sh "$BUILD/edge_one.stim" "$BUILD/edge_one"
python3 tools/refmodel.py "$BUILD/edge_one.stim" "$BUILD/edge_one/trace.jsonl" | tail -1
if grep -q '"wake":1' "$BUILD/edge_one/trace.jsonl"; then echo "FAIL: 单轮误唤醒"; exit 1; fi
bash sim/run_sim.sh "$BUILD/edge_tailreset.stim" "$BUILD/edge_tailreset" +RESET_AT=16
python3 tools/refmodel.py "$BUILD/edge_tailreset.stim" "$BUILD/edge_tailreset/trace.jsonl" --reset-at 16 | tail -1

echo "== [9/9] Yosys 综合: 可综合性 + 无锁存器 + 单元统计 =="
if command -v yosys >/dev/null 2>&1; then
    mkdir -p reports
    yosys -s synth/synth.ys > "$BUILD/yosys_log.txt" 2>&1
    cp "$BUILD/yosys_log.txt" reports/synth_report.txt
    grep -E "Number of cells|Found and reported" "$BUILD/yosys_log.txt" || true
    echo "综合网表: build/synth_netlist.json; 报告归档: reports/synth_report.txt"
else
    echo "跳过: 未安装 yosys"
fi

echo
echo "ALL SELFTESTS PASSED"
