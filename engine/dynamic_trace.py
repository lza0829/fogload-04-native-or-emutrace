"""动态调试迹：拉起样本并收集解码阶段事件（可挂 GDB 摘要）。"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import List

from engine.catalog import binary_path, get_sample
from engine.paths import RUNS_DIR
from engine.present import lines_of, table, view
from engine.dualtrace import (
    DEFAULT_ARM,
    alignment_table,
    adjudicate,
    authority_head_lines,
    chain_digest,
    delivery_line,
    empty_trace,
    parse_trace_file,
)
from engine.emu_trace import run_emu
from engine.authority import current_arm, stamp_current


def _try_gdb_summary(binary: Path, trace_file: Path) -> List[str]:
    gdb = shutil.which("gdb")
    if not gdb:
        return ["本机未找到 gdb，本轮仅用运行时转储迹。"]
    # 轻量：只确认能附加符号，不阻塞主路径
    try:
        proc = subprocess.run(
            [gdb, "-batch", "-ex", "file " + str(binary), "-ex", "info functions decode"],
            capture_output=True,
            text=True,
            timeout=8,
        )
        snippet = (proc.stdout or proc.stderr or "").strip().splitlines()[:6]
        return ["gdb 符号摘要："] + (snippet or ["（无额外输出）"])
    except Exception as exc:  # noqa: BLE001
        return [f"gdb 试探未完成：{exc}"]


def run_dynamic(sample_id: str) -> dict:
    meta = get_sample(sample_id)
    binary = binary_path(sample_id)
    if not binary.is_file():
        return view("动态调试迹", f"{meta['name']} 二进制缺失。", lines=["请先编译样本"])

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:10]
    trace_path = RUNS_DIR / f"{sample_id}-{run_id}.trace"
    if trace_path.exists():
        trace_path.unlink()

    env = os.environ.copy()
    env["FOGLOAD_DUMP"] = "1"
    env["FOGLOAD_TRACE"] = str(trace_path)

    started = time.time()
    proc = subprocess.run(
        [str(binary)],
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    elapsed_ms = round((time.time() - started) * 1000, 2)

    events: List[str] = []
    hex_rows = []
    payload = ""
    keypoints: List[str] = []
    if trace_path.is_file():
        for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("EVENT "):
                events.append(line[6:])
            elif line.startswith("HEX "):
                hx = line[4:].strip()
                hex_rows.append([events[-1] if events else "-", hx[:48] + ("…" if len(hx) > 48 else "")])
            elif line.startswith("PAYLOAD "):
                payload = line[8:]
            elif line.startswith("KEYPOINT "):
                keypoints.append(line[9:])

    gdb_lines = _try_gdb_summary(binary, trace_path)
    ok = proc.returncode == 0 and bool(payload)

    summary = (
        f"{meta['name']} 动态跑完，退出码 {proc.returncode}，耗时 {elapsed_ms} ms；"
        f"捕获阶段 {len(events)} 个；荷载{'已出现' if payload else '未出现'}"
    )
    out = view(
        "动态调试迹",
        summary,
        lines=lines_of(
            f"运行编号 {run_id}",
            f"标准输出：{(proc.stdout or '').strip() or '（空）'}",
            *gdb_lines,
            f"关键点动态出现：{'、'.join(keypoints) if keypoints else '无'}",
        ),
        table_data=table(["阶段", "内存片十六进制摘录"], hex_rows or [["（无）", "-"]]),
    )
    out.update(
        {
            "ok": ok,
            "sample_id": sample_id,
            "run_id": run_id,
            "trace_path": str(trace_path),
            "payload": payload,
            "keypoints": keypoints,
            "events": events,
            "elapsed_ms": elapsed_ms,
        }
    )

    # ---- 双链同时采集：native=上面真实进程的本地调试迹；emu=纯 Python 用户态仿真迹 ----
    native_ct = parse_trace_file(trace_path, chain="native")
    emu_ct = None
    emu_source = "unavailable"
    emu_error = None
    emu_path = RUNS_DIR / f"{sample_id}-{run_id}.emu.trace"
    try:
        emu_bundle = run_emu(sample_id, run_id=run_id, trace_path=emu_path)
        emu_ct = emu_bundle.get("trace")
        emu_source = str(emu_bundle.get("source") or "unknown")
        emu_error = emu_bundle.get("error")
    except Exception as exc:  # noqa: BLE001 - 仿真侧故障不得拖垮本地链页面
        emu_error = repr(exc)
    if emu_ct is None:
        emu_ct = empty_trace("emu", f"仿真链未产出迹：{emu_error or '未知原因'}")

    arm = current_arm() or DEFAULT_ARM
    verdict = adjudicate(native_ct, emu_ct, arm, case_id=sample_id)

    out["_base_lines"] = list(out["lines"])
    out["_base_table"] = out["table"]
    out["emu_trace_path"] = str(emu_path)
    out["emu_source"] = emu_source
    out["_chain_traces"] = {"native": native_ct, "emu": emu_ct}
    out["chains"] = {"native": chain_digest(native_ct), "emu": chain_digest(emu_ct)}
    out["dual"] = verdict
    out["verdict_id"] = verdict["verdict_id"]
    out["winner_arm"] = verdict["winner_arm"]
    out["winner_label"] = verdict["winner_label"]
    out["winner_chain"] = verdict["winner_chain"]
    out["has_conflict"] = verdict["has_conflict"]
    out["consistent"] = verdict["consistent"]
    out["chain_gap"] = verdict["chain_gap"]
    # 未选拨号时也直接给双链对拍表（默认按本地链口径标胜出）
    out["table"] = alignment_table(verdict)
    out["lines"] = [
        *out["_base_lines"],
        *authority_head_lines(verdict),
        delivery_line(verdict),
        f"仿真链来源：{emu_source}" + (f"；异常：{emu_error}" if emu_error else ""),
    ]
    # 拨号已选时交由权威层按当前臂重写（与荷载还原/关键点同一裁决核心）
    return stamp_current(out)
