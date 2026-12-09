#!/usr/bin/env python3
"""生成全部演示激励:

1. demo_continuous.stim  连续扫描演示(8 轮, 鬼键出现/独立键松开/歧义解除)
2. demo_firstkey.stim    首键唤醒演示: 空闲 4 轮进待机, 按住 (r2,c3) 两个
                         待机轮后唤醒, 首帧轮次接续, 随后每 8 拍一帧
3. demo_noise.stim       单拍误报演示: 常规模式的单拍列噪声只造成一帧幻影;
                         待机中的单拍列噪声不唤醒不出帧; 最后真实长按对照
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "tools"))
from scenario import format_stim  # noqa: E402

ROW_N = COL_N = 8

# ---------- 1. 连续扫描演示(物理设定见各轮注释) ----------
# 每轮给定"读到按下"的坐标集合。
# 轮 3-5 含完整 2x2: 其中 (3,4) 是无二极管矩阵的鬼键, 在列读数上同样为按下。
ROUNDS = [
    [(2, 3)],
    [(2, 3), (5, 6), (3, 0)],
    [(0, 0), (0, 4), (3, 0), (3, 4)],
    [(0, 0), (0, 4), (3, 0), (3, 4)],
    [(0, 0), (0, 4), (3, 0), (3, 4)],               # (5,6) 已松开
    [(0, 0), (3, 0)],                               # (0,4)/(3,4) 松开, 矩形打破
    [],
    [(1, 1), (4, 7), (6, 2)],
]


def round_cols(pressed):
    rows = [0xFF] * ROW_N
    for r, c in pressed:
        rows[r] &= ~(1 << c)
    return rows


def gen_continuous(out_dir):
    stim_path = os.path.join(out_dir, "demo_continuous.stim")
    desc_path = os.path.join(out_dir, "demo_continuous.desc")
    lines = ["# 8x8 连续扫描演示: 每拍一个 col_n(十六进制, 低有效), 8 拍一轮\n"]
    desc = ["# 每轮物理按下键(生成激励用, 仿真不读取)\n"]
    for idx, pressed in enumerate(ROUNDS, 1):
        desc.append(f"round {idx}: {pressed}\n")
        lines.append(f"# ---- round {idx} ----\n")
        for col_n in round_cols(pressed):
            lines.append(f"{col_n:02X}\n")
    with open(stim_path, "w", encoding="utf-8") as fh:
        fh.writelines(lines)
    with open(desc_path, "w", encoding="utf-8") as fh:
        fh.writelines(desc)
    print(f"wrote {stim_path} ({len(ROUNDS) * ROW_N} cycles)")


def main():
    out_dir = os.path.dirname(os.path.abspath(__file__))
    gen_continuous(out_dir)

    # ---------- 2. 首键唤醒 ----------
    # 拍 1-32 全松(轮 1-4) -> 拍 33/34 过渡, 拍 35 起待机;
    # 拍 41 按住 (r2,c3) -> 待机轮 [35..66] 首次读到, 轮 [67..98] 再次读到
    # -> 拍 95 唤醒, 拍 96 出首帧(轮次接续 id=5), 耗时 96-41=55 拍(<=96)。
    text = format_stim(
        keys=[(2, 3, 41, 0)], noise=[], n_beats=150,
        title="首键唤醒: 空闲 4 轮进待机, 按住 (r2,c3) 两轮无歧义读到后唤醒")
    path = os.path.join(out_dir, "demo_firstkey.stim")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"wrote {path} (150 cycles)")

    # ---------- 3. 单拍误报 ----------
    # 拍 3: 常规模式单拍噪声 -> 轮 1 帧出现幻影键 (r2,c3), 轮 2 即消失;
    # 轮 2-5 全松 -> 拍 43 起待机; 拍 51(待机 row2 槽首)单拍噪声 ->
    # 仅一个待机轮读到幻影, 不唤醒不出帧; 拍 120 起按住 (r5,c1) 真实唤醒。
    text = format_stim(
        keys=[(5, 1, 120, 0)], noise=[(3, 3), (51, 3)], n_beats=220,
        title="单拍误报: 单拍列噪声在常规/待机下都不造成误唤醒")
    path = os.path.join(out_dir, "demo_noise.stim")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"wrote {path} (220 cycles)")


if __name__ == "__main__":
    main()
