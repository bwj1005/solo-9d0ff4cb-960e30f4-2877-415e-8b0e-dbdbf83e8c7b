#!/usr/bin/env python3
"""8x8 矩阵扫描(含电池待机控制)的独立参考模型 + Icarus trace 比对器。

参考模型按规格独立实现:
  - 常规: 每 8 拍一轮, 列读数低有效(col_n), 1=按下取反;
    任意两行两列四交点全按下 => 四键歧义, 沿用上一轮确认状态;
    其余键按本轮读数更新; 末行采样后 1 拍输出(<=8 拍), 每轮一次。
  - 待机: 连续 4 轮全松(本轮读数全 0, 蕴含无歧义)后经 2 拍过渡进入;
    每行占 4 拍槽, 仅槽首拍驱动并采样, 一轮 32 拍, 任意连续 32 个
    待机拍至多 8 拍驱动; 待机不出帧(frame_valid 与 standby 不重叠);
    同一键相邻两个待机轮无歧义按下 => 唤醒, 该轮结果作首帧(轮次接续),
    随后每 8 拍一帧; 复位回常规扫描, 从首行重扫, 轮次从 1 开始。

激励文件可带指令注释(仅用于唤醒耗时检查, 不影响行为建模):
  # key rR cC press P release R     键(R,C)在拍 P 按下, 拍 R 松开(0=按住到结束)
  # noise beat B col C              拍 B 列 C 的单拍列噪声

用法:
  refmodel.py stim.txt trace.jsonl [--reset-at CYC] [--n N] [--json]
退出码 0 = 全部一致, 1 = 有差异。
"""
import argparse
import json
import re
import sys

ROW_N = COL_N = 8
STBY_DIV = 4          # 待机槽宽(拍/行), 与 RTL 参数一致
IDLE_ROUNDS = 4       # 进待机所需连续全松轮数
ENTRY_BEATS = 2       # 进待机过渡拍数
DRIVE_WINDOW = 32     # 待机驱动预算窗口(拍)
DRIVE_MAX = 8         # 窗内至多驱动拍数
WAKE_BUDGET = 96      # 按下到首帧的最大拍数

_KEY_RE = re.compile(r"^#\s*key\s+r(\d+)\s+c(\d+)\s+press\s+(\d+)\s+release\s+(\d+)")
_NOISE_RE = re.compile(r"^#\s*noise\s+beat\s+(\d+)\s+col\s+(\d+)")


def parse_stim(path, n=None):
    """解析激励文件。返回 (stim, keys, noise):
    stim 为逐拍 col_n(低有效)列表; keys 为 (r,c,press,release) 四元组;
    noise 为 (beat,col) 二元组(仅记录, 行为由 col_n 决定)。"""
    stim, keys, noise = [], [], []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            m = _KEY_RE.match(s)
            if m:
                keys.append(tuple(int(g) for g in m.groups()))
                continue
            m = _NOISE_RE.match(s)
            if m:
                noise.append((int(m.group(1)), int(m.group(2))))
                continue
            s = s.split("#", 1)[0].strip()
            if not s:
                continue
            stim.append(int(s, 16) & 0xFF)
    if n is not None:
        stim = stim[:n]
    return stim, keys, noise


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


class ScanModel:
    """逐拍镜像 RTL 状态机(常规 -> 过渡 -> 待机 -> 唤醒)。"""

    def __init__(self, stby_div=STBY_DIV, idle_rounds=IDLE_ROUNDS):
        self.stby_div = stby_div
        self.idle_rounds = idle_rounds
        self.reset()

    def reset(self):
        self.mode = "active"        # active / entry / standby
        self.row = 0                # 下一采样行
        self.slot = 0               # 待机槽相位
        self.idle = 0               # 连续全松轮计数
        self.entry_cnt = 0          # 过渡拍计数(1/2)
        self.prev_unambig = 0       # 上一待机轮 raw&~ghost
        self.held = 0               # 上轮确认状态
        self.round_cnt = 0          # 已输出轮数(待机不消耗)
        self.samples = [[0] * COL_N for _ in range(ROW_N)]
        self.pending = None         # (frame_id, confirmed, ghost, wake, row7_cycle)
        self.standby_rounds = []    # 本待机段各轮 {"cycle","unambig"}(唤醒检查用)

    @property
    def standby(self):
        return self.mode == "standby"

    def driven_row(self):
        """当前拍(下一采样沿)驱动的行号; 不驱动返回 None。"""
        if self.mode == "active":
            return self.row
        if self.mode == "entry":
            return None
        return self.row if self.slot == 0 else None

    def _judge(self):
        """与 RTL 相同的鬼键判定与确认值(在末行采样拍调用)。"""
        ghost = ghost_map_of(self.samples)
        raw = 0
        for r in range(ROW_N):
            for c in range(COL_N):
                if self.samples[r][c]:
                    raw |= 1 << (r * COL_N + c)
        confirmed = (raw & ~ghost) | (self.held & ghost)
        return ghost, confirmed, raw

    def step(self, col_n, cyc):
        """处理采样拍 cyc。返回 ((standby, driven_row), frame|None):
        standby/driven_row 为本拍采样前的模式与驱动行(对齐 beat 事件);
        frame 为本拍输出的帧(上一拍末行/唤醒产生, 对齐 frame 事件)。"""
        frame = None
        if self.pending is not None:
            fid, confirmed, ghost, wake, row7cyc = self.pending
            frame = {"cycle": cyc, "frame_id": fid, "latency": cyc - row7cyc,
                     "confirmed": bitstr(confirmed), "ambiguous": bitstr(ghost),
                     "wake": 1 if wake else 0, "_confirmed_int": confirmed}
            self.pending = None
        info = (self.standby, self.driven_row())

        row = self.driven_row()
        if row is not None:
            pressed = (~col_n) & 0xFF
            self.samples[row] = [(pressed >> c) & 1 for c in range(COL_N)]

        if self.mode == "entry":
            # 过渡拍: 不驱动不采样, 第 2 拍末正式进待机
            if self.entry_cnt >= ENTRY_BEATS:
                self.entry_cnt = 0
                self.mode = "standby"
            else:
                self.entry_cnt += 1
            self.row = 0
            self.slot = 0
            self.idle = 0
            self.prev_unambig = 0
        elif self.mode == "active":
            if self.row == ROW_N - 1:
                ghost, confirmed, raw = self._judge()
                self.held = confirmed
                self.round_cnt += 1
                self.pending = (self.round_cnt, confirmed, ghost, False, cyc)
                self.row = 0
                if raw == 0:      # 全松(蕴含无歧义)
                    if self.idle == self.idle_rounds - 1:
                        self.mode = "entry"
                        self.entry_cnt = 1
                    else:
                        self.idle += 1
                else:
                    self.idle = 0
            else:
                self.row += 1
        else:  # standby
            if self.slot == 0:
                if self.row == ROW_N - 1:
                    # 待机轮数据齐备: 更新沿用状态与唤醒历史, 判定唤醒
                    ghost, confirmed, raw = self._judge()
                    self.held = confirmed
                    cur = raw & ~ghost
                    self.standby_rounds.append({"cycle": cyc, "unambig": cur,
                                                "raw": raw})
                    wake = (self.prev_unambig & cur) != 0
                    self.prev_unambig = cur
                    if wake:
                        # 唤醒: 本轮结果作首帧(轮次接续), 转常规扫描
                        self.mode = "active"
                        self.round_cnt += 1
                        self.pending = (self.round_cnt, confirmed, ghost, True, cyc)
                        self.row = 0
                        self.slot = 0
                    else:
                        self.slot = 1
                else:
                    self.slot = 1
            elif self.slot == self.stby_div - 1:
                self.slot = 0
                self.row = 0 if self.row == ROW_N - 1 else self.row + 1
            else:
                self.slot += 1
        return info, frame


def run_model(stim, reset_at=None):
    """回放激励, 返回 (beats, frames, model):
    beats[cycle] = {"standby":0/1,"row":r/-1}; frames 为模型帧事件列表。"""
    model = ScanModel()
    beats = {}
    frames = []
    cyc = 0
    i = 0
    n = len(stim)
    reset_left = 0
    while i < n:
        if reset_left > 0:
            # 复位窗口拍(共 3 拍): 激励照常消耗但不采样, 待发帧被清空,
            # 窗口结束后状态全清, 从 row0 重扫, 轮次从 1 重计。
            cyc += 1
            i += 1
            reset_left -= 1
            model.pending = None
            if reset_left == 0:
                model.reset()
            continue

        cyc += 1
        col_n = stim[i]
        i += 1
        (stby, row), frame = model.step(col_n, cyc)
        beats[cyc] = {"standby": 1 if stby else 0,
                      "row": row if row is not None else -1}
        if frame is not None:
            frames.append(frame)

        # 本拍采样后进入 3 拍复位窗口(与 testbench 无条件一致)
        if reset_at is not None and cyc == reset_at:
            reset_left = 3

    # 激励耗尽后的拖尾拍: 末轮/唤醒的待发帧仍会输出;
    # 但若复位窗延伸到激励之外, DUT 在复位中清空待发帧, 不产生拖尾帧
    if model.pending is not None and reset_left == 0:
        fid, confirmed, ghost, wake, row7cyc = model.pending
        frames.append({"cycle": cyc + 1, "frame_id": fid,
                       "latency": cyc + 1 - row7cyc,
                       "confirmed": bitstr(confirmed), "ambiguous": bitstr(ghost),
                       "wake": 1 if wake else 0, "_confirmed_int": confirmed})
    return beats, frames, model


def drive_budget_check(got_beats):
    """任意连续 DRIVE_WINDOW 个待机拍至多 DRIVE_MAX 拍驱动。
    返回 (ok, max_drives, worst_window|None)。"""
    by_cycle = {ev["cycle"]: ev for ev in got_beats}
    stby = sorted(c for c, ev in by_cycle.items() if ev["standby"] == 1)
    groups = []
    for c in stby:
        if groups and c == groups[-1][-1] + 1:
            groups[-1].append(c)
        else:
            groups.append([c])
    max_drives = 0
    worst = None
    for g in groups:
        for i in range(0, len(g) - (DRIVE_WINDOW - 1)):
            window = g[i:i + DRIVE_WINDOW]
            d = sum(1 for c in window if by_cycle[c]["row"] >= 0)
            if d > max_drives:
                max_drives = d
                worst = (window[0], window[-1])
    return max_drives <= DRIVE_MAX, max_drives, worst


def key_wake_checks(keys, got_frames, model, n_beats):
    """按指令键检查唤醒耗时。

    规格: 待机时若无歧义的单键一直按住, 从按下起 WAKE_BUDGET 拍内须收到
    含该键的首帧。若该键曾被判歧义(如与其他键构成鬼键矩形), 96 拍预算
    自歧义解除(最后一个非无歧义待机轮)起算; "同一键连续两轮无歧义读到
    才唤醒"的精确时点由模型逐拍比对另行保证。"""
    checks = []
    for (r, c, press, release) in keys:
        k = r * COL_N + c
        first = None
        for f in got_frames:
            if f["cycle"] >= press and (int(f["confirmed"], 2) >> k) & 1:
                first = f
                break
        entry = {"key": f"r{r}c{c}", "press": press,
                 "release": release if release > 0 else None}
        if first is not None:
            # 预算起点: 按下拍; 若期间曾被判歧义/未读到, 自最后一轮解除起算
            t0 = press
            premise_clean = True
            seen_read = False
            for rd in model.standby_rounds:
                if rd["cycle"] <= press or rd["cycle"] >= first["cycle"]:
                    continue
                if (rd["raw"] >> k) & 1:
                    seen_read = True
                    if not (rd["unambig"] >> k) & 1:
                        premise_clean = False   # 读到但歧义
                        t0 = rd["cycle"]
                elif seen_read:
                    premise_clean = False       # 按住期间未读到(不应发生)
                    t0 = rd["cycle"]
            entry["frame_cycle"] = first["cycle"]
            entry["frame_id"] = first["frame_id"]
            entry["latency"] = first["cycle"] - press
            entry["budget_from"] = t0
            entry["ok"] = first["cycle"] - t0 <= WAKE_BUDGET
            entry["note"] = ("首帧含该键" if premise_clean
                             else "曾判歧义, 预算自歧义解除起算")
        else:
            # 无帧: 若在相邻两个待机轮均无歧义读到该键, 则规格要求唤醒出帧
            rounds = model.standby_rounds
            need = any(((rounds[j]["unambig"] >> k) & 1)
                       and ((rounds[j + 1]["unambig"] >> k) & 1)
                       for j in range(len(rounds) - 1))
            entry["frame_cycle"] = None
            entry["latency"] = None
            entry["ok"] = not need
            entry["note"] = ("按住且连续两轮无歧义读到, 应唤醒而未出帧"
                             if need else "未持续按住/有歧义, 不出帧正确")
        checks.append(entry)
    return checks


def compare(stim_path, trace_path, reset_at=None, n=None):
    stim, keys, _noise = parse_stim(stim_path, n)
    beats, frames, model = run_model(stim, reset_at)

    with open(trace_path, "r", encoding="utf-8") as fh:
        got_events = [json.loads(line) for line in fh if line.strip()]

    errors = []
    got_beats = [e for e in got_events if e["event"] == "beat"]
    got_frames = [e for e in got_events if e["event"] == "frame"]

    # 1) 逐拍对照: 模式/驱动行/激励/行驱动编码
    if len(got_beats) != len(beats):
        errors.append(f"beat 事件数不符 DUT={len(got_beats)} ref={len(beats)}")
    for ev in got_beats:
        cyc = ev["cycle"]
        exp = beats.get(cyc)
        if exp is None:
            errors.append(f"cycle {cyc}: 意外的 beat 事件")
            continue
        if ev["standby"] != exp["standby"]:
            errors.append(f"cycle {cyc}: 模式不符 DUT standby={ev['standby']} "
                          f"ref={exp['standby']}")
        if ev["row"] != exp["row"]:
            errors.append(f"cycle {cyc}: 驱动行不符 DUT={ev['row']} ref={exp['row']}")
        drive = ev["drive"]
        if drive.count("1") > 1:
            errors.append(f"cycle {cyc}: row_drive 多位有效 {drive}")
        dec_row = 7 - drive.find("1") if "1" in drive else -1
        if dec_row != ev["row"]:
            errors.append(f"cycle {cyc}: row={ev['row']} 与 drive={drive} 不一致")
        if cyc <= len(stim) and ev["col_n"] != bitstr(stim[cyc - 1], 8):
            errors.append(f"cycle {cyc}: col_n 与激励不符")

    # 2) 帧对照: 数量/拍号/轮次/延迟/位图/唤醒标记
    if len(got_frames) != len(frames):
        errors.append(f"输出帧数不符 DUT={len(got_frames)} ref={len(frames)}")
    for idx, (got, exp) in enumerate(zip(got_frames, frames)):
        for key in ("cycle", "frame_id", "latency", "confirmed", "ambiguous", "wake"):
            if got.get(key) != exp[key]:
                errors.append(f"帧 {idx + 1} 字段 {key} 不符: "
                              f"DUT={got.get(key)} ref={exp[key]}")
        if exp["latency"] > 8:
            errors.append(f"帧 {idx + 1} 输出延迟 {exp['latency']} 拍, 超过 8 拍要求")

    # 3) 帧与待机不重叠: 帧有效窗(标号拍+1 的间隔)不得处于待机
    got_by_cycle = {ev["cycle"]: ev for ev in got_beats}
    for f in got_frames:
        nxt = got_by_cycle.get(f["cycle"] + 1)
        if nxt is not None and nxt["standby"] == 1:
            errors.append(f"帧 {f['frame_id']} (cycle {f['cycle']}) 有效窗落入待机拍")

    # 4) 待机驱动预算: 任意连续 32 个待机拍至多 8 拍驱动
    budget_ok, max_drives, worst = drive_budget_check(got_beats)
    if not budget_ok:
        errors.append(f"待机驱动超预算: 连续 32 拍内驱动 {max_drives} 拍 "
                      f"(窗口 {worst}), 要求 <=8")

    # 5) 唤醒耗时: 无歧义单键按住, 96 拍内须收到含该键的首帧
    key_checks = key_wake_checks(keys, got_frames, model, len(stim))
    for chk in key_checks:
        if not chk["ok"]:
            if chk["latency"] is not None:
                errors.append(f"键 {chk['key']} 唤醒耗时 {chk['latency']} 拍"
                              f"(预算起点拍 {chk['budget_from']}), "
                              f"超过 {WAKE_BUDGET} 拍要求")
            else:
                errors.append(f"键 {chk['key']}: {chk['note']}")

    return {
        "ok": not errors,
        "errors": errors,
        "n_beats": len(beats),
        "n_frames": len(frames),
        "frames": frames,
        "got_frames": got_frames,
        "beats": got_beats,
        "key_checks": key_checks,
        "drive_budget": {"ok": budget_ok, "max_drives": max_drives,
                         "window": DRIVE_WINDOW, "limit": DRIVE_MAX,
                         "worst": worst},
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
        print(f"参考模型帧数: {result['n_frames']}, 采样拍数: {result['n_beats']}")
        budget = result["drive_budget"]
        print(f"待机驱动预算: 任意连续 {budget['window']} 拍内最多驱动 "
              f"{budget['max_drives']} 拍(要求 <={budget['limit']})")
        for chk in result["key_checks"]:
            if chk["latency"] is not None:
                print(f"键 {chk['key']}: 拍 {chk['press']} 按下 -> "
                      f"拍 {chk['frame_cycle']} 首帧, 耗时 {chk['latency']} 拍"
                      f"(预算自拍 {chk['budget_from']} 起 {WAKE_BUDGET} 拍)"
                      f"{'，' + chk['note'] if chk['note'] != '首帧含该键' else ''}")
            else:
                print(f"键 {chk['key']}: {chk['note']}")
        if result["ok"]:
            print("PASS: DUT 输出与参考模型在逐拍驱动/模式、帧轮次/延迟/位图、"
                  "待机预算、唤醒耗时上全部一致")
        else:
            print("FAIL:")
            for err in result["errors"]:
                print("  -", err)
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
