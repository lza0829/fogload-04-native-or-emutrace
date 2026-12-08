"""冲突样本库（fixtures/dualtrace/cases）的登记、加载与裁决视图。

这些用例是题面「冲突样本上最终正文在两边之间要对调可核」的固定考场：
每个用例一对 native/emu 迹，裁决走与线上完全相同的 ``dualtrace.adjudicate``，
页面与校验脚本都从这里取数，避免另写一套判定。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.dualtrace import (
    ARM_NATIVE,
    DEFAULT_ARM,
    alignment_table,
    adjudicate,
    authority_head_lines,
    delivery_line,
    parse_trace_file,
)
from engine.dial_store import topic
from engine.paths import ROOT
from engine.present import lines_of, table, view

CASES_DIR = ROOT / "fixtures" / "dualtrace" / "cases"
MANIFEST_PATH = CASES_DIR / "cases.json"

_KIND_LABELS = {
    "conflict": "双迹冲突",
    "noise": "噪声/陷阱",
    "gap": "截断缺口",
    "consistent": "双链一致",
}


def _labels() -> dict[str, str]:
    return (topic().get("labels") or {}) if topic() else {}


def load_manifest() -> dict[str, Any]:
    if MANIFEST_PATH.is_file():
        try:
            return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    # 清单缺失时扫描目录兜底
    cases = []
    if CASES_DIR.is_dir():
        for d in sorted(p for p in CASES_DIR.iterdir() if p.is_dir()):
            if (d / "native.trace").is_file() and (d / "emu.trace").is_file():
                cases.append({"id": d.name, "dir": d.name, "title": d.name, "kind": "conflict"})
    return {"schema": "fogload.dualtrace-cases.v1", "cases": cases}


def list_cases() -> list[dict[str, Any]]:
    return list(load_manifest().get("cases") or [])


def get_case(case_id: str) -> dict[str, Any]:
    for c in list_cases():
        if c.get("id") == case_id:
            return c
    raise KeyError(case_id)


def case_paths(case_id: str) -> tuple[Path, Path]:
    meta = get_case(case_id)
    d = CASES_DIR / str(meta.get("dir") or case_id)
    return d / "native.trace", d / "emu.trace"


def adjudicate_case(case_id: str, arm: str | None = None, round_no: int = 1) -> dict[str, Any]:
    meta = get_case(case_id)
    native_path, emu_path = case_paths(case_id)
    native = parse_trace_file(native_path, chain="native")
    emu = parse_trace_file(emu_path, chain="emu")
    return adjudicate(
        native,
        emu,
        arm or DEFAULT_ARM,
        case_id=case_id,
        round_no=round_no,
        labels=_labels(),
    )


def resolve_arm(arm: str | None) -> str:
    """显式 arm 优先；否则取当前拨号；再否则默认本地链。"""
    if arm in (ARM_NATIVE, "trace_prefer_emu"):
        return arm
    try:
        from engine.dial_store import read_dial

        dial_arm = read_dial().get("arm")
        if dial_arm in (ARM_NATIVE, "trace_prefer_emu"):
            return dial_arm
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_ARM


def list_cases_view(arm: str | None = None) -> dict[str, Any]:
    arm = resolve_arm(arm)
    rows = []
    for c in list_cases():
        cid = c["id"]
        verdict = "未裁决"
        winner_label = "-"
        delivered = "-"
        try:
            v = adjudicate_case(cid, arm=arm)
            verdict = "一致" if v["consistent"] else ("冲突" if v["has_conflict"] else "缺口")
            winner_label = v["winner_label"]
            delivered = v["payload_stripped"] or "（空）"
        except Exception as exc:  # noqa: BLE001 - 列表页不能因单个用例崩
            verdict = f"裁决异常：{exc}"
        rows.append(
            [
                cid,
                c.get("title") or cid,
                _KIND_LABELS.get(c.get("kind"), c.get("kind") or "-"),
                verdict,
                (c.get("native_body") or "（无 PAYLOAD）")[:40],
                (c.get("emu_body") or "（无 PAYLOAD）")[:40],
                f"{winner_label}胜出 → {delivered[:36]}",
            ]
        )
    out = view(
        "双链冲突样本库",
        f"共 {len(rows)} 个对拍用例；当前裁决口径：{_labels().get(arm, arm)}。"
        "切换裁决臂后重跑，冲突用例的交付正文与胜出标记会一起改口。",
        lines=lines_of(
            "每个用例都有 native.trace（本地调试迹）与 emu.trace（用户态仿真迹）两份迹。",
            "冲突时只认拨号选定的一条链；迹内 MARKER/RING 行仅为噪声，不参与裁决。",
        ),
        table_data=table(
            ["用例编号", "标题", "类型", "当前裁决", "本地正文", "仿真正文", "当前胜出交付"],
            rows,
        ),
    )
    out.update({"ok": True, "arm": arm, "winner_arm": arm, "cases": list_cases()})
    return out


def case_view(case_id: str, arm: str | None = None) -> dict[str, Any]:
    meta = get_case(case_id)
    arm = resolve_arm(arm)
    v = adjudicate_case(case_id, arm=arm)
    head = authority_head_lines(v)
    out = view(
        f"双链对拍·{meta.get('title') or case_id}",
        f"{case_id}：{_KIND_LABELS.get(meta.get('kind'), meta.get('kind') or '-')}；"
        f"胜出链={v['winner_label']}；双链{'一致' if v['consistent'] else ('冲突 ' + str(len(v['conflicts'])) + ' 处' if v['has_conflict'] else '存在缺口')}。",
        lines=lines_of(
            *head,
            delivery_line(v),
            meta.get("description") or "",
            f"裁决编号 {v['verdict_id']}（第 {v['round']} 轮）；"
            f"异常/噪声 {len(v['anomalies'])} 条、标记 {v['native']['mark_count'] + v['emu']['mark_count']} 行。",
        ),
        table_data=alignment_table(v),
    )
    out.update(
        {
            "ok": True,
            "case_id": case_id,
            "case_title": meta.get("title") or case_id,
            "arm": arm,
            "active_arm": arm,
            "policy_applied": True,
            "winner_arm": v["winner_arm"],
            "winner_label": v["winner_label"],
            "winner_chain": v["winner_chain"],
            "has_conflict": v["has_conflict"],
            "consistent": v["consistent"],
            "chain_gap": v["chain_gap"],
            "payload": v["payload"],
            "keypoints": v["keypoints"],
            "dual": v,
        }
    )
    return out
