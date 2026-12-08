#!/usr/bin/env python3
"""8x8 矩阵扫描的独立参考模型 + Icarus trace 比对器。

参考模型按规格独立实现:
  - 每 8 拍一轮, 列读数低有效(col_n), 1=按下取反;
  - 任意两行两列四交点全按下 => 四键歧义, 沿用上一轮确认状态;
  - 其余键按本轮读数更新;
  - 复位丢弃未输出轮次、清空确认状态、从第一行重扫;
  - 输出在末行采样后 1 拍产生(<=8 拍), 每轮一次。

用法:
  refmodel.py stim.txt trace.jsonl [--reset-at CYC] [--n N]
退出码 0 = 全部一致, 1 = 有差异。
"""
import argparse
import json
import sys

ROW_N = COL_N = 8


def parse_stim(path, n=None):
    """解析激励文件: 每行 2 位十六进制(低有效列读数), # 注释, 空行跳过。"""
    stim = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            stim.append(int(line, 16) & 0xFF)
    if n is not None:
        stim = stim[:n]
    return stim


def ghost_map_of(round_pressed):
    """round_pressed: 8x8 的 0/1 矩阵(1=按下)。返回 64 位歧义位图(int)。

    位序与 RTL 一致: 键(r,c) -> bit (r*8+c), 即 bit0=r0c0, bit63=r7c7;
    bitstr 从左到右为 r7c7..r0c0。
    """
    ghost = 0
    for r1 in range(ROW_N):
        for r2 in range(r1 + 1, ROW_N):
            for c1 in range(COL_N):
                for c2 in range(c1 + 1, COL_N):
                    if (round_pressed[r1][c1] and round_pressed[r1][c2]
                            and round_pressed[r2][c1] and round_pressed[r2][c2]):
                        for r in (r1, r2):
                            for c in (c1, c2):
                                ghost |= 1 << (r * COL_N + c)
    return ghost


def bitstr(value, width=64):
    """与 testbench 的 %064b 一致: 索引 0 在最右, 字符串左为高位。"""
    return format(value & ((1 << width) - 1), f"0{width}b")


def reference_frames(stim, reset_at=None):
    """逐沿仿真参考模型, 拍号约定与 testbench 完全一致。

    * 初始 3 拍复位不消耗激励; 激励第 0 条对齐复位后 row0 采样拍(cycle 1)。
    * 每条激励对应一个 DUT 活动拍; 中途复位窗口(3 拍)照常消耗 3 条激励但
      不采样, 且复位会清空待发帧/确认状态, 行指针归零、轮次重新从 1 计。
    * 末行(row7)采样拍计算鬼键与确认值, 帧事件在下一拍产生(latency=1);
      若下一拍落入复位窗口则该帧被复位抑制(与 DUT 行为一致)。
    返回 (frames, sample_rows): frame 字典列表与采样拍 -> 行号映射。
    """
    held = 0                       # 上次确认状态
    frames = []
    sample_rows = {}
    cyc = 0
    row = 0
    frame_id = 0
    round_pressed = [[0] * COL_N for _ in range(ROW_N)]
    pending = None                 # 下一拍待发的帧
    reset_left = 0
    n = len(stim)
    i = 0

    while i < n:
        if reset_left > 0:
            # 复位窗口拍(共 3 拍): 激励照常消耗但不采样, 待发帧被清空。
            # 窗口结束后行指针/确认状态/轮次全部归零, 下一采样拍从 row0 起。
            cyc += 1
            i += 1
            reset_left -= 1
            pending = None
            if reset_left == 0:
                row = 0
                held = 0
                frame_id = 0
                round_pressed = [[0] * COL_N for _ in range(ROW_N)]
            continue

        cyc += 1
        col_n = stim[i]
        i += 1

        # 上一拍末行产生的帧在本拍输出
        if pending is not None:
            frames.append(pending)
            pending = None

        sample_rows[cyc] = row
        pressed = (~col_n) & 0xFF
        # 与 RTL 一致: sample_view[r][c] 取列总线的 bit c,
        # 即列 c 的按下状态 = pressed 的第 c 位。
        round_pressed[row] = [(pressed >> c) & 1 for c in range(COL_N)]

        if row == ROW_N - 1:
            ghost = ghost_map_of(round_pressed)
            raw = 0
            for r in range(ROW_N):
                for c in range(COL_N):
                    if round_pressed[r][c]:
                        raw |= 1 << (r * COL_N + c)
            confirmed = (raw & ~ghost) | (held & ghost)
            held = confirmed
            frame_id += 1
            # 与 testbench 的下降沿观测约定一致: 帧在末行拍的下一拍被记录,
            # 记录拍号就是 cyc+1(末行拍 cyc, 帧流水在其后第一个沿可见)
            pending = {
                "event": "frame",
                "cycle": cyc + 1,
                "frame_id": frame_id,
                "latency": 1,
                "confirmed": bitstr(confirmed),
                "ambiguous": bitstr(ghost),
                "_raw": bitstr(raw),
            }
            row = 0
            round_pressed = [[0] * COL_N for _ in range(ROW_N)]
        else:
            row += 1

        # 本拍采样后进入 3 拍复位窗口(与 testbench 无条件一致)
        if reset_at is not None and cyc == reset_at:
            reset_left = 3

    # 激励耗尽后的拖尾拍: 末轮的待发帧仍会输出(无复位抑制)
    if pending is not None:
        frames.append(pending)

    return frames, sample_rows


def compare(stim_path, trace_path, reset_at=None, n=None):
    stim = parse_stim(stim_path, n)
    exp_frames, sample_rows = reference_frames(stim, reset_at)

    with open(trace_path, "r", encoding="utf-8") as fh:
        got_events = [json.loads(line) for line in fh if line.strip()]

    errors = []
    got_samples = [e for e in got_events if e["event"] == "sample"]
    got_frames = [e for e in got_events if e["event"] == "frame"]

    # 1) 采样行号/拍数对照
    for ev in got_samples:
        exp_row = sample_rows.get(ev["cycle"])
        if exp_row is None:
            errors.append(f"cycle {ev['cycle']}: 意外的采样事件")
        elif exp_row != ev["row"]:
            errors.append(
                f"cycle {ev['cycle']}: 行号不符 DUT={ev['row']} ref={exp_row}")
        # 列读数回查: pressed 必须是 col_n 的取反
        if ev["pressed"] != bitstr(((~int(ev["col_n"], 2)) & 0xFF), 8):
            errors.append(f"cycle {ev['cycle']}: pressed 与 col_n 取反不一致")
    if len(got_samples) != len(sample_rows):
        errors.append(
            f"采样拍数不符 DUT={len(got_samples)} ref={len(sample_rows)}")

    # 2) 帧数量、轮次、输出延迟(<=8)、位图逐位对照
    if len(got_frames) != len(exp_frames):
        errors.append(
            f"输出帧数不符 DUT={len(got_frames)} ref={len(exp_frames)}")
    for idx, (got, exp) in enumerate(zip(got_frames, exp_frames)):
        for key in ("cycle", "frame_id", "latency", "confirmed", "ambiguous"):
            if got.get(key) != exp[key]:
                errors.append(
                    f"帧 {idx + 1} 字段 {key} 不符: DUT={got.get(key)} ref={exp[key]}")
        if got["latency"] > 8:
            errors.append(
                f"帧 {idx + 1} 输出延迟 {got['latency']} 拍, 超过 8 拍要求")

    return {
        "ok": not errors,
        "errors": errors,
        "n_cycles_modeled": len(sample_rows),
        "n_frames": len(exp_frames),
        "frames": exp_frames,
        "samples": got_samples,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stim")
    ap.add_argument("trace")
    ap.add_argument("--reset-at", type=int, default=None)
    ap.add_argument("--n", type=int, default=None)
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args()

    result = compare(args.stim, args.trace, args.reset_at, args.n)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"参考模型帧数: {result['n_frames']}, "
              f"采样拍数: {result['n_cycles_modeled']}")
        if result["ok"]:
            print("PASS: DUT 输出与参考模型在采样、轮次、延迟、确认键位、"
                  "歧义位图上全部一致")
        else:
            print("FAIL:")
            for err in result["errors"]:
                print("  -", err)
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
