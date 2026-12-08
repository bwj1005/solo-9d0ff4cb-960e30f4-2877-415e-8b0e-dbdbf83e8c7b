#!/usr/bin/env python3
"""生成连续扫描演示激励(8 轮 x 8 拍 = 64 拍)。

物理设定(列读数 col_n 低有效, 文件中存十六进制):
  轮 1  仅独立键 (r2,c3) 按下
  轮 2  独立键 (r2,c3) + (r5,c6) + (r3,c0); (r3,c0) 随后进入歧义矩形,
        它在轮 2 已确认按下, 用于展示歧义期"沿用上轮状态"
  轮 3  矩形构型: (r0,c0)(r0,c4)(r3,c0) 三个真实键, 无二极管使鬼键
        (r3,c4) 也导通 => 列读数上 2x2 四交点全按下, 四键标记歧义:
        (r3,c0) 沿用上轮=按下, 其余三角沿用上轮=松开;
        独立键 (r2,c3)(r5,c6) 不在矩形内, 正常更新
  轮 4  矩形构型保持 => 四键仍歧义, 确认状态继续沿用
  轮 5  矩形构型仍在, 但独立键 (r5,c6) 松开 => 歧义键状态不变, 独立键可正常松开
  轮 6  松开 (r0,c4) 打破矩形 => 歧义解除, 剩余真实键按本轮读数更新
  轮 7  全部松开
  轮 8  新组合 (r1,c1)(r4,c7)(r6,c2), 无 2x2, 全部正常更新
"""
import os

ROW_N = COL_N = 8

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


def main():
    out_dir = os.path.dirname(os.path.abspath(__file__))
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
    print(f"wrote {stim_path} ({sum(1 for _ in ROUNDS) * ROW_N} cycles)")


if __name__ == "__main__":
    main()
