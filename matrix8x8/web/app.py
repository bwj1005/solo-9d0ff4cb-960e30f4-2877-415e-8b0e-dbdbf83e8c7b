#!/usr/bin/env python3
"""Flask 试跑页: 填写逐拍列读数 -> Icarus 仿真 -> 参考模型对照 -> 展示结果。

路由:
  GET  /            试跑表单(预填连续扫描演示)
  POST /run         运行仿真并展示采样/位图/输出拍数对照
  GET  /demo/<name> 载入内置演示激励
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
}


def read_demo_text(name):
    path = os.path.join(DEMO_DIR, DEMOS[name]["file"])
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def run_simulation(stim_text, reset_at=None, vcd=False):
    """在临时目录中跑 Icarus(经 sim/run_sim.sh, 自动处理辅助程序路径),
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
    default_text = read_demo_text("continuous")
    return render_template("index.html", demos=DEMOS, stim_text=default_text)


@app.route("/demo/<name>")
def demo(name):
    if name not in DEMOS:
        return redirect(url_for("index"))
    return render_template("index.html", demos=DEMOS,
                           stim_text=read_demo_text(name),
                           demo_title=DEMOS[name]["title"])


@app.route("/run", methods=["POST"])
def run():
    stim_text = request.form.get("stim_text", "")
    reset_raw = request.form.get("reset_at", "").strip()
    reset_at = int(reset_raw) if reset_raw else None
    vcd = request.form.get("vcd") == "on"

    stdout, events, result, error = run_simulation(
        stim_text, reset_at=reset_at, vcd=vcd)

    frames = [e for e in events if e["event"] == "frame"]
    samples = [e for e in events if e["event"] == "sample"]
    return render_template(
        "result.html",
        stim_text=stim_text, reset_at=reset_at,
        stdout=stdout, frames=frames, samples=samples,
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
