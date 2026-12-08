#!/usr/bin/env bash
# 编译并运行仿真, 然后用 Python 参考模型比对 trace。
# 用法: sim/run_sim.sh <stim_file> <work_dir> [extra vvp args...]
# 环境变量:
#   IVL_BIN  iverilog/vvp 所在 bin 目录(非标准安装位置时使用)
set -euo pipefail

STIM_FILE=$1
WORK_DIR=$2
shift 2 || true

ROOT_DIR=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$WORK_DIR"

IVERILOG=${IVL_BIN:+$IVL_BIN/}iverilog
VVP=${IVL_BIN:+$IVL_BIN/}vvp

# 定位 ivl 辅助程序目录(ivlpp/ivl 等); 标准安装在 /usr/lib/<triplet>/ivl
IVL_LIB=""
for cand in \
    /usr/lib/x86_64-linux-gnu/ivl \
    /usr/lib/ivl \
    "$(dirname "${IVL_BIN:-/usr/bin}")/lib/x86_64-linux-gnu/ivl"; do
    if [ -x "$cand/ivlpp" ]; then IVL_LIB=$cand; break; fi
done

if [ -n "$IVL_LIB" ]; then
    "$IVERILOG" -g2005 -Wall -B"$IVL_LIB" -o "$WORK_DIR/sim.vvp" \
        "$ROOT_DIR/rtl/matrix_scan.v" "$ROOT_DIR/sim/tb_matrix_scan.v"
else
    "$IVERILOG" -g2005 -Wall -o "$WORK_DIR/sim.vvp" \
        "$ROOT_DIR/rtl/matrix_scan.v" "$ROOT_DIR/sim/tb_matrix_scan.v"
fi

"$VVP" "$WORK_DIR/sim.vvp" \
    "+STIM=$STIM_FILE" \
    "+TRACE=$WORK_DIR/trace.jsonl" \
    "$@" | tee "$WORK_DIR/sim_stdout.txt"
