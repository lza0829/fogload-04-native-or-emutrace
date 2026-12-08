"""
雾载控制面。对外观测接口只返回 title/summary/lines/table，禁止把原始大包甩给页面。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from engine.catalog import SAMPLES, get_sample, list_samples_view
from engine.dynamic_trace import run_dynamic
from engine.fail_compare import compare_paths
from engine.keypoint import compare_keypoints
from engine.memslice import slices_for
from engine.payload_recover import recover
from engine.paths import ROOT, SRC_DIR
from engine.static_scan import scan_sample
from harness.suite import run_suite
from engine.dial_store import read_dial, write_dial, topic
from engine.policy_runtime import surface_ready
from engine.dualtrace_rounds import run_live_rounds
from engine.dualtrace_cases import case_view, list_cases_view

app = FastAPI(title="雾载", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def ui_only(payload: dict) -> dict:
    """剥掉内部字段，页面侧绝不渲染原始结构包。"""
    out: dict[str, Any] = {
        "title": payload.get("title") or "",
        "summary": payload.get("summary") or "",
        "lines": list(payload.get("lines") or []),
    }
    if "table" in payload and payload["table"] is not None:
        out["table"] = payload["table"]
    # 合取报告纯文本
    if payload.get("report"):
        out["report"] = payload["report"]
    # 仅放行少量布尔/标量供角标与胜出标记，不放嵌套对象/原始结构包
    for k in (
        "ok",
        "static_failed",
        "active_arm",
        "active_label",
        "policy_applied",
        "winner_arm",
        "winner_label",
        "winner_chain",
        "has_conflict",
        "consistent",
        "chain_gap",
        "stable",
        "arm",
        "label",
        "case_id",
        "case_title",
        "round_count",
        "payload",
        "keypoints",
    ):
        if k in payload and payload[k] is not None:
            out[k] = payload[k]
    return out


class SuiteBody(BaseModel):
    sample_ids: Optional[list[str]] = None


class DialBody(BaseModel):
    arm: Optional[str] = None


@app.on_event("startup")
def _ensure_bins() -> None:
    build = ROOT / "samples" / "build.sh"
    if build.is_file():
        subprocess.run(["sh", str(build)], cwd=str(ROOT / "samples"), check=False)


@app.get("/api/health")
def health():
    return ui_only(
        {
            "title": "健康",
            "summary": "雾载控制面可用",
            "lines": [f"样本源码目录 {SRC_DIR}", f"样本数 {len(SAMPLES)}"],
            "ok": True,
        }
    )


@app.get("/api/samples")
def api_samples():
    return ui_only(list_samples_view())


@app.get("/api/static")
def api_static(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(scan_sample(sample_id))


@app.get("/api/dynamic")
def api_dynamic(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(run_dynamic(sample_id))


@app.get("/api/payload")
def api_payload(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(recover(sample_id))


@app.get("/api/keypoints")
def api_keypoints(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(compare_keypoints(sample_id))


@app.get("/api/memslice")
def api_memslice(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(slices_for(sample_id))


@app.get("/api/contrast")
def api_contrast(sample_id: str = Query("alpha")):
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(compare_paths(sample_id))


@app.get("/api/dualtrace")
def api_dualtrace(sample_id: str = Query("alpha"), rounds: int = Query(3, ge=1, le=12)):
    """双链同时采集 + 多轮对拍（裁决口径跟随当前拨号）。"""
    try:
        get_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(404, "样本不存在") from exc
    return ui_only(run_live_rounds(sample_id, rounds=rounds))


@app.get("/api/dualtrace/cases")
def api_dualtrace_cases(arm: Optional[str] = Query(None)):
    """冲突/陷阱样本库列表（每个用例一对 native/emu 迹）。"""
    return ui_only(list_cases_view(arm=arm))


@app.get("/api/dualtrace/case/{case_id}")
def api_dualtrace_case(case_id: str, arm: Optional[str] = Query(None)):
    """单个冲突样本的双链对拍与胜出裁决；arm 可显式覆盖（不写拨号）。"""
    try:
        return ui_only(case_view(case_id, arm=arm))
    except KeyError as exc:
        raise HTTPException(404, "冲突样本不存在") from exc




@app.get("/api/dial")
def api_dial_get():
    t = topic()
    dial = read_dial()
    ready, reason = surface_ready()
    arms = t.get("arms") or []
    labels = t.get("labels") or {}
    rows = [[a, labels.get(a, a), "当前" if dial.get("arm") == a else "-"] for a in arms]
    return ui_only(
        {
            "title": "裁决选择",
            "summary": reason,
            "lines": [
                f"当前：{dial.get('label') or dial.get('arm') or '未选定'}",
                f"可选：{' / '.join(labels.get(a, a) for a in arms) if arms else '（空）'}",
            ],
            "table": {"headers": ["模块", "标签", "选中"], "rows": rows},
            "ok": ready,
            "arm": dial.get("arm"),
            "label": dial.get("label"),
        }
    )


@app.post("/api/dial")
def api_dial_set(body: DialBody):
    t = topic()
    arms = t.get("arms") or []
    labels = t.get("labels") or {}
    arm = body.arm
    if arm is not None and arm not in arms:
        raise HTTPException(400, "不在可选裁决集合")
    dial = write_dial(arm, labels.get(arm) if arm else None)
    ready, reason = surface_ready()
    return ui_only(
        {
            "title": "裁决选择",
            "summary": reason,
            "lines": [f"已写入：{dial.get('label') or dial.get('arm') or '已清空'}"],
            "ok": ready,
            "arm": dial.get("arm"),
            "label": dial.get("label"),
        }
    )

@app.post("/api/suite")
def api_suite(body: SuiteBody):
    result = run_suite(body.sample_ids)
    # 合取页只要摘要/表格/报告，不要嵌套 contrast 对象
    cleaned = ui_only(result)
    return cleaned


@app.post("/api/rebuild")
def api_rebuild():
    build = ROOT / "samples" / "build.sh"
    proc = subprocess.run(["sh", str(build)], cwd=str(ROOT / "samples"), capture_output=True, text=True)
    return ui_only(
        {
            "title": "编译样本",
            "summary": "成功" if proc.returncode == 0 else "失败",
            "lines": [
                (proc.stdout or "").strip() or "（无标准输出）",
                (proc.stderr or "").strip() or "（无标准错误）",
            ],
            "ok": proc.returncode == 0,
        }
    )
