"""用户态仿真链（emu）。

不执行样本指令，而是在 Python 里按样本的解码语义做一次用户态模拟：
从样本 ELF 符号表取出编码表（``ENC/PART_A/...``），执行
「取表 -> 逐字节 XOR -> 分段合并」的计划，按仿真器自己的切片粒度
（与本地 C 转储的整片粒度不同）写出同协议迹文件，再交裁决内核对拍。

这样两条链各自独立吐迹：native 链是真实进程运行时转储，emu 链是
纯模拟还原；alpha/beta 两链结果一致（单链一致样本继续过）。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.catalog import binary_path, get_sample
from engine.dualtrace import ChainTrace, parse_trace_text
from engine.elfmini import read_symbols
from engine.paths import RUNS_DIR

# 源码中的编码常量（仅在 ELF 符号读取失败时兜底；与 samples/src/*.c 一致）
_FALLBACK_SYMBOLS: dict[str, dict[str, str]] = {
    "alpha": {
        "ENC": "1c151d16151b1e771b160a121b6060323b283835287739363f3b283b34393f772a28352e35393536772c69",
        "KP1": "323b283835287739363f3b283b34393f",
        "KP2": "2a28352e35393536772c69",
    },
    "beta": {
        "PART_A": "757263761a63787c72794b",
        "PART_B": "445e5b4152451a505643521a0e06",
        "KP1": "757263761a63787c7279",
        "KP2": "445e5b4152451a50564352",
    },
}


@dataclass
class Op:
    """一个解码操作。op: load=原样取表；xor=逐字节异或；concat=拼接子操作。"""

    op: str
    sym: str | None = None
    key: int | None = None
    parts: list["Op"] | None = None

    def eval(self, tables: dict[str, bytes]) -> bytes:
        if self.op == "load":
            return bytes(tables[self.sym])
        if self.op == "xor":
            src = tables[self.sym]
            key = self.key or 0
            return bytes(b ^ key for b in src)
        if self.op == "concat":
            return b"".join(p.eval(tables) for p in (self.parts or []))
        raise ValueError(f"未知仿真操作：{self.op}")


def _xor(sym: str, key: int) -> Op:
    return Op(op="xor", sym=sym, key=key)


def _load(sym: str) -> Op:
    return Op(op="load", sym=sym)


def _concat(*parts: Op) -> Op:
    return Op(op="concat", parts=list(parts))


@dataclass
class EmuPlan:
    sample_id: str
    chunk: int  # 仿真链 HEX 切片字节数（刻意区别于本地链的整片）
    symbol_names: list[str]
    stages: list[tuple[str, Op]]
    payload: Op
    keypoints: list[Op]


PLANS: dict[str, EmuPlan] = {
    "alpha": EmuPlan(
        sample_id="alpha",
        chunk=11,
        symbol_names=["ENC", "KP1", "KP2"],
        stages=[
            ("enter_main", _load("ENC")),
            ("xor_decode", _xor("ENC", 0x5A)),
            ("after_decode", _xor("ENC", 0x5A)),
        ],
        payload=_xor("ENC", 0x5A),
        keypoints=[_xor("KP1", 0x5A), _xor("KP2", 0x5A)],
    ),
    "beta": EmuPlan(
        sample_id="beta",
        chunk=8,
        symbol_names=["PART_A", "PART_B", "KP1", "KP2"],
        stages=[
            ("enter_main", _load("PART_A")),
            ("part_a", _xor("PART_A", 0x37)),
            ("part_b", _xor("PART_B", 0x37)),
            ("merged", _concat(_xor("PART_A", 0x37), _xor("PART_B", 0x37))),
        ],
        payload=_concat(_xor("PART_A", 0x37), _xor("PART_B", 0x37)),
        keypoints=[_xor("KP1", 0x37), _xor("KP2", 0x37)],
    ),
}


def load_tables(sample_id: str) -> tuple[dict[str, bytes], str]:
    """返回编码表与数据来源标记（elf-symtab / embedded-fallback）。"""
    plan = PLANS.get(sample_id)
    tables: dict[str, bytes] = {}
    source = "plan-only"
    binary = binary_path(sample_id)
    if binary.is_file():
        try:
            got = read_symbols(binary, plan.symbol_names if plan else [])
            if got and all(n in got for n in (plan.symbol_names if plan else [])):
                tables = got
                source = "elf-symtab"
        except Exception:  # noqa: BLE001 - 仿真链不能因 ELF 解析失败而崩
            tables = {}
    if not tables and plan:
        for name, hx in _FALLBACK_SYMBOLS.get(sample_id, {}).items():
            tables[name] = bytes.fromhex(hx)
        source = "embedded-fallback"
    return tables, source


def _emit_trace(plan: EmuPlan, tables: dict[str, bytes]) -> tuple[str, list[bytes]]:
    """按计划模拟并生成行协议文本；返回 (迹文本, 各阶段缓冲)。"""
    out: list[str] = []
    stage_bufs: list[bytes] = []
    for stage_name, op in plan.stages:
        buf = op.eval(tables)
        stage_bufs.append(buf)
        out.append(f"EVENT stage={stage_name} len={len(buf)}")
        # 仿真器按固定小块切片吐 HEX（与本地 dump_trace 的整片一行不同）
        for i in range(0, len(buf), plan.chunk):
            out.append("HEX " + buf[i : i + plan.chunk].hex())
    payload = plan.payload.eval(tables)
    out.append("PAYLOAD " + payload.decode("ascii", errors="replace"))
    for kp in plan.keypoints:
        out.append("KEYPOINT " + kp.eval(tables).decode("ascii", errors="replace"))
    return "\n".join(out) + "\n", stage_bufs


def run_emu(sample_id: str, run_id: str | None = None, trace_path: str | Path | None = None) -> dict[str, Any]:
    """跑一遍用户态仿真链，落盘迹文件并返回解析结果（永不抛出）。"""
    meta = get_sample(sample_id)
    run_id = run_id or uuid.uuid4().hex[:10]
    path = Path(trace_path) if trace_path else (RUNS_DIR / f"{sample_id}-{run_id}.emu.trace")
    started = time.time()
    result: dict[str, Any] = {
        "chain": "emu",
        "sample_id": sample_id,
        "run_id": run_id,
        "trace_path": str(path),
        "trace": None,
        "source": "unavailable",
        "elapsed_ms": 0.0,
        "ok": False,
        "error": None,
    }
    plan = PLANS.get(sample_id)
    if plan is None:
        result["error"] = f"样本 {sample_id} 没有仿真计划"
        result["trace"] = parse_trace_text("", "emu", str(path))
        return result
    try:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        tables, source = load_tables(sample_id)
        text, _bufs = _emit_trace(plan, tables)
        path.write_text(text, encoding="utf-8")
        trace: ChainTrace = parse_trace_text(text, chain="emu", source=str(path))
        result.update(
            source=source,
            trace=trace,
            ok=bool(trace.payload),
            elapsed_ms=round((time.time() - started) * 1000, 2),
        )
    except Exception as exc:  # noqa: BLE001 - 双链采集的 emu 侧必须容错
        result["error"] = repr(exc)
        result["trace"] = parse_trace_text("", "emu", str(path))
    result["label"] = meta["name"]
    return result
