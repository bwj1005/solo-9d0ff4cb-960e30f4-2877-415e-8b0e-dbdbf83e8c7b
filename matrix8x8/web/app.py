#!/usr/bin/env python3
"""Flask 试跑台: 设置键的行列/按松拍次/单拍列噪声 -> Icarus 仿真 ->
参考模型对照 -> 逐拍行驱动、确认帧、唤醒耗时可视化。

路由:
  GET  /            场景表单(键/噪声/拍数) + 原始激励表单(预填首键演示)
  POST /run         生成激励(或直接用原始激励), 跑仿真并展示结果
  GET  /demo/<name> 载入内置演示(连续扫描/首键唤醒/单拍误报)
  POST /synth       运行 Yosys 综合, 展示单元数与锁存器检查结果
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from flask import Flask, Response, redirect, render_template, request, url_for

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))

from refmodel import compare, parse_stim
from scenario import format_stim

DEMO_DIR = os.path.join(ROOT_DIR, "demos")
RTL = os.path.join(ROOT_DIR, "rtl", "matrix_scan.v")
TB = os.path.join(ROOT_DIR, "sim", "tb_matrix_scan.v")
SYNTH_YS = os.path.join(ROOT_DIR, "synth", "synth.ys")

app = Flask(__name__)

DEMOS = {
    "continuous": {
        "file": "demo_continuous.stim",
        "title": "连续扫描: 鬼键出现 / 独立键松开 / 歧义解除 (8 轮)",
    },
    "firstkey": {
        "file": "demo_firstkey.stim",
        "title": "首键唤醒: 空闲 4 轮进待机, 按住 (r2,c3) 两轮后唤醒接续",
    },
    "noise": {
        "file": "demo_noise.stim",
        "title": "单拍误报: 常规/待机中的单拍列噪声都不造成误唤醒",
    },
}

MAX_KEYS = 6
MAX_NOISE = 3


def read_demo_text(name):
    path = os.path.join(DEMO_DIR, DEMOS[name]["file"])
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _padded(form, name, count):
    """取表单多值字段并补齐到定长(缺省/空字段 -> "")。"""
    values = form.getlist(name)
    return [(values[i] if i < len(values) else "").strip()
            for i in range(count)]


def parse_scenario(form):
    """解析场景表单, 返回 (keys, noise, n_beats, reset_at, error)。"""
    keys = []
    rows = _padded(form, "key_row", MAX_KEYS)
    cols = _padded(form, "key_col", MAX_KEYS)
    presses = _padded(form, "key_press", MAX_KEYS)
    releases = _padded(form, "key_release", MAX_KEYS)
    for i in range(MAX_KEYS):
        if not rows[i]:
            continue
        try:
            r = int(rows[i])
            c = int(cols[i])
            p = int(presses[i])
            rel = int(releases[i]) if releases[i] else 0
        except ValueError:
            return None, None, None, None, f"键 {i + 1} 的行列/拍次须为整数"
        if not (0 <= r <= 7 and 0 <= c <= 7):
            return None, None, None, None, f"键 {i + 1} 行列须在 0..7"
        if p < 1:
            return None, None, None, None, f"键 {i + 1} 按下拍次须 >=1"
        if rel != 0 and rel <= p:
            return None, None, None, None, f"键 {i + 1} 松开拍次须大于按下拍次(或 0=按住)"
        keys.append((r, c, p, rel))

    noise = []
    nbeats = _padded(form, "noise_beat", MAX_NOISE)
    ncols = _padded(form, "noise_col", MAX_NOISE)
    for i in range(MAX_NOISE):
        if not nbeats[i]:
            continue
        try:
            b = int(nbeats[i])
            cn = int(ncols[i])
        except ValueError:
            return None, None, None, None, f"噪声 {i + 1} 的拍次/列须为整数"
        if b < 1 or not (0 <= cn <= 7):
            return None, None, None, None, f"噪声 {i + 1} 拍次须 >=1, 列在 0..7"
        noise.append((b, cn))

    try:
        n_beats = int((form.get("n_beats") or "").strip())
    except ValueError:
        return None, None, None, None, "总拍数须为整数"
    if not (8 <= n_beats <= 20000):
        return None, None, None, None, "总拍数须在 8..20000"
    reset_raw = (form.get("reset_at") or "").strip()
    reset_at = None
    if reset_raw:
        try:
            reset_at = int(reset_raw)
        except ValueError:
            return None, None, None, None, "复位拍次须为整数"
        if not (1 <= reset_at < n_beats):
            return None, None, None, None, "复位拍次须在 1..总拍数-1"
    return keys, noise, n_beats, reset_at, None


def run_simulation(stim_text, reset_at=None, vcd=False):
    """在临时目录中跑 Icarus(经 sim/run_sim.sh),
    返回 (stdout, trace 事件列表, 比对结果, 错误信息)。"""
    work = tempfile.mkdtemp(prefix="matrix8x8_")
    try:
        stim_path = os.path.join(work, "stim.txt")
        trace_path = os.path.join(work, "trace.jsonl")
        with open(stim_path, "w", encoding="utf-8") as fh:
            fh.write(stim_text)

        try:
            parse_stim(stim_path)
        except ValueError as exc:
            return "", [], None, f"激励解析失败: {exc}"

        cmd = ["bash", os.path.join(ROOT_DIR, "sim", "run_sim.sh"),
               stim_path, work]
        if reset_at is not None:
            cmd.append(f"+RESET_AT={reset_at}")
        if vcd:
            cmd.append("+VCD")
        run = subprocess.run(cmd, capture_output=True, text=True,
                             cwd=ROOT_DIR, timeout=120)
        stdout = run.stdout + run.stderr
        if run.returncode != 0:
            return stdout, [], None, "仿真编译/运行失败"

        events = []
        if os.path.exists(trace_path):
            with open(trace_path, "r", encoding="utf-8") as fh:
                events = [json.loads(line) for line in fh if line.strip()]

        result = compare(stim_path, trace_path, reset_at=reset_at)
        return stdout, events, result, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def standby_episodes(beats):
    """从 beat 事件提取待机区间 [(start, end), ...](闭区间, 拍号)。"""
    episodes = []
    for ev in beats:
        if ev["standby"] == 1:
            if episodes and ev["cycle"] == episodes[-1][1] + 1:
                episodes[-1][1] = ev["cycle"]
            else:
                episodes.append([ev["cycle"], ev["cycle"]])
    return episodes


def run_synthesis():
    """运行 Yosys, 返回 (报告文本, 单元统计 dict, 错误信息)。"""
    work = tempfile.mkdtemp(prefix="matrix8x8_synth_")
    try:
        build_dir = os.path.join(work, "build")
        os.makedirs(build_dir, exist_ok=True)
        # 脚本内的相对路径替换为绝对路径, 在临时目录执行
        ys_text = open(SYNTH_YS, encoding="utf-8").read()
        ys_text = ys_text.replace("build/", f"{build_dir}/")
        ys_text = ys_text.replace("rtl/matrix_scan.v", RTL)
        ys_local = os.path.join(work, "synth.ys")
        with open(ys_local, "w", encoding="utf-8") as fh:
            fh.write(ys_text)

        proc = subprocess.run(["yosys", "-s", ys_local],
                              capture_output=True, text=True, timeout=180)
        report = proc.stdout + proc.stderr
        if proc.returncode != 0:
            return report, None, "Yosys 失败: 存在锁存器/不可综合结构或断言未通过"

        # 从网表 JSON 统计单元与触发器
        netlist_path = os.path.join(build_dir, "synth_netlist.json")
        summary = None
        if os.path.exists(netlist_path):
            with open(netlist_path, encoding="utf-8") as fh:
                netlist = json.load(fh)
            from collections import Counter
            modules = netlist.get("modules", {})
            for mod_name, mod in modules.items():
                types = Counter(c["type"] for c in mod.get("cells", {}).values())
                ff = sum(v for t, v in types.items() if "DFF" in t)
                latch = sum(v for t, v in types.items() if "DLATCH" in t)
                summary = {
                    "module": mod_name,
                    "num_cells": sum(types.values()),
                    "num_ff": ff,
                    "num_latch": latch,
                    "types": dict(sorted(types.items())),
                }
                break
        return report, summary, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.route("/")
def index():
    default_text = read_demo_text("firstkey")
    return render_template("index.html", demos=DEMOS, stim_text=default_text,
                           max_keys=MAX_KEYS, max_noise=MAX_NOISE,
                           sc_keys=[("2", "3", "41", "")],
                           sc_noise=[], sc_n_beats=150, sc_reset_at="")


@app.route("/demo/<name>")
def demo(name):
    if name not in DEMOS:
        return redirect(url_for("index"))
    return render_template("index.html", demos=DEMOS,
                           stim_text=read_demo_text(name),
                           demo_title=DEMOS[name]["title"],
                           max_keys=MAX_KEYS, max_noise=MAX_NOISE,
                           sc_keys=[], sc_noise=[], sc_n_beats=150,
                           sc_reset_at="")


@app.route("/run", methods=["POST"])
def run():
    mode = request.form.get("mode", "scenario")
    vcd = request.form.get("vcd") == "on"

    if mode == "scenario":
        keys, noise, n_beats, reset_at, error = parse_scenario(request.form)
        if error:
            return render_template("result.html", error=error, stdout="",
                                   result=None, frames=[], beats=[],
                                   episodes=[], stim_text="", reset_at=None)
        stim_text = format_stim(keys, noise, n_beats, reset_at,
                                title="web scenario")
    else:
        stim_text = request.form.get("stim_text", "")
        reset_raw = request.form.get("reset_at", "").strip()
        reset_at = int(reset_raw) if reset_raw else None

    stdout, events, result, error = run_simulation(
        stim_text, reset_at=reset_at, vcd=vcd)

    frames = [e for e in events if e["event"] == "frame"]
    beats = [e for e in events if e["event"] == "beat"]
    episodes = standby_episodes(beats)
    return render_template(
        "result.html",
        stim_text=stim_text, reset_at=reset_at,
        stdout=stdout, frames=frames, beats=beats,
        episodes=episodes,
        result=result, error=error)


@app.route("/synth", methods=["GET", "POST"])
def synth():
    if request.method == "GET":
        return render_template("synth.html", report=None, stat=None, error=None)
    report, stat, error = run_synthesis()
    return render_template("synth.html", report=report, stat=stat, error=error)


@app.route("/healthz")
def healthz():
    return Response("ok\n", mimetype="text/plain")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
