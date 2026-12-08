#!/usr/bin/env python3
"""随机激励生成器: 生成若干轮随机按键(含 2x2 鬼键构型), 供回归测试。

用法: gen_random.py --rounds N --seed S
输出到 stdout, 每行一拍 col_n(十六进制), 8 拍一轮。
"""
import argparse
import random

ROW_N = COL_N = 8


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    print(f"# random stim: rounds={args.rounds} seed={args.seed}")
    for _ in range(args.rounds):
        pressed = set()
        # 30% 概率植入一个完整 2x2 鬼键矩形
        if rng.random() < 0.3:
            r1, r2 = sorted(rng.sample(range(ROW_N), 2))
            c1, c2 = sorted(rng.sample(range(COL_N), 2))
            pressed.update({(r1, c1), (r1, c2), (r2, c1), (r2, c2)})
        # 再随机加 0~4 个独立键
        for _ in range(rng.randint(0, 4)):
            pressed.add((rng.randrange(ROW_N), rng.randrange(COL_N)))
        rows = [0xFF] * ROW_N
        for r, c in pressed:
            rows[r] &= ~(1 << c)
        for col_n in rows:
            print(f"{col_n:02X}")


if __name__ == "__main__":
    main()
