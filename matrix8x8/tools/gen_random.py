#!/usr/bin/env python3
"""随机回归激励生成器(共仿真场景, 覆盖常规/待机/唤醒/鬼键/噪声/再入待机)。

用法: gen_random.py --beats N --seed S [--reset-at C]
输出到 stdout: 带指令注释的逐拍 col_n 激励(8 拍一轮的常规段 + 32 拍一轮的
待机段由扫描节奏自动对齐)。
"""
import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenario import format_stim  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--beats", type=int, default=480)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--reset-at", type=int, default=None)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    n = args.beats

    keys, noise = [], []
    # 阶段 1: 开局不按(拍 1..~34 自动进待机)
    # 阶段 2: 一个长按键 -> 待机唤醒, 随后松开
    r, c = rng.randrange(8), rng.randrange(8)
    p1 = rng.randint(40, 60)
    keys.append((r, c, p1, p1 + rng.randint(70, 110)))
    # 阶段 3: 松开后静默 -> 再入待机
    # 阶段 4: 2x2 鬼键矩形长按(四键歧义, 不应唤醒)
    if rng.random() < 0.7:
        r1, r2 = sorted(rng.sample(range(8), 2))
        c1, c2 = sorted(rng.sample(range(8), 2))
        p2 = p1 + rng.randint(160, 210)
        for (rr, cc) in ((r1, c1), (r1, c2), (r2, c1), (r2, c2)):
            keys.append((rr, cc, p2, min(p2 + rng.randint(60, 100), n - 1)))
    # 阶段 5: 独立键长拍到结束 -> 最终唤醒并保持
    keys.append((rng.randrange(8), rng.randrange(8),
                 n - rng.randint(100, 150), 0))
    # 短按键(不足以构成连续两轮, 不应唤醒)
    for _ in range(rng.randint(1, 3)):
        pp = rng.randint(30, n - 40)
        keys.append((rng.randrange(8), rng.randrange(8),
                     pp, pp + rng.choice([8, 16, 24])))
    # 单拍列噪声若干
    for _ in range(rng.randint(4, 10)):
        noise.append((rng.randint(1, n), rng.randrange(8)))

    sys.stdout.write(format_stim(
        keys, noise, n, args.reset_at,
        title=f"random scenario: seed={args.seed} beats={n}"))


if __name__ == "__main__":
    main()
