#!/usr/bin/env python3
"""键时间线 -> 逐拍 col_n 激励生成器(与 DUT 扫描节奏共仿真)。

网页与回归共用: 用户只描述"哪个键哪拍按下/松开、哪拍有列噪声",
本模块按参考模型的扫描节奏(常规每拍一行 / 待机每 4 拍一行)把键时间线
翻译成逐拍 col_n; 非驱动拍(待机槽空闲拍/过渡拍/复位窗)给全 1(不采样)。

拍号约定: 拍 1 = 复位释放后首个采样拍; 复位窗(3 拍)照常占拍号。
键按下区间为 [press, release), release=0 表示按住到结束。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from refmodel import COL_N, ROW_N, ScanModel  # noqa: E402


def generate_stim(keys, noise, n_beats, reset_at=None):
    """共仿真生成逐拍 col_n 列表(长度 n_beats, 低有效)。

    keys:  [(r, c, press, release)]  键(r,c)在拍 press 按下, 拍 release 松开,
                                     release=0 表示按住到结束;
    noise: [(beat, col)]             拍 beat 列 col 强制读到 0(单拍列噪声);
    reset_at: 在该拍采样后插入 3 拍同步复位(与 testbench 一致)。
    """
    model = ScanModel()
    stim = []
    cyc = 0
    reset_left = 0
    while cyc < n_beats:
        if reset_left > 0:
            cyc += 1
            reset_left -= 1
            stim.append(0xFF)          # 复位窗内不采样, 列读数给全 1
            if reset_left == 0:
                model.reset()
            continue
        cyc += 1
        row = model.driven_row()
        col = 0xFF
        if row is not None:
            for (r, c, press, release) in keys:
                if r == row and press <= cyc and (release == 0 or cyc < release):
                    col &= ~(1 << c)
        for (beat, cn) in noise:
            if beat == cyc:
                col &= ~(1 << cn)
        stim.append(col)
        model.step(col, cyc)
        if reset_at is not None and cyc == reset_at:
            reset_left = 3
    return stim


def format_stim(keys, noise, n_beats, reset_at=None, title=None):
    """生成带指令注释的激励文本(指令供参考模型做唤醒耗时检查)。"""
    lines = []
    if title:
        lines.append(f"# {title}")
    for (r, c, press, release) in keys:
        lines.append(f"# key r{r} c{c} press {press} release {release}")
    for (beat, cn) in noise:
        lines.append(f"# noise beat {beat} col {cn}")
    if reset_at:
        lines.append(f"# reset at beat {reset_at}")
    for col in generate_stim(keys, noise, n_beats, reset_at):
        lines.append(f"{col:02X}")
    return "\n".join(lines) + "\n"
