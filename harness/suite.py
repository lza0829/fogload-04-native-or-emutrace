"""多目标合取套件。"""

from __future__ import annotations

from typing import List

from engine.catalog import SAMPLES
from engine.dynamic_trace import run_dynamic
from engine.fail_compare import compare_paths
from engine.keypoint import compare_keypoints
from engine.payload_recover import recover
from engine.present import lines_of, table, view
from engine.static_scan import scan_sample
from engine.policy_runtime import surface_ready, apply_to_bundle


def run_suite(sample_ids: List[str] | None = None) -> dict:
    ids = sample_ids or [s["id"] for s in SAMPLES]
    rows = []
    all_ok = True
    details = []
    winner_rows: list[tuple] = []

    for sid in ids:
        static = scan_sample(sid)
        dyn = apply_to_bundle(run_dynamic(sid))
        rec = apply_to_bundle(recover(sid, dynamic=dyn))
        keys = apply_to_bundle(compare_keypoints(sid, dynamic=dyn))
        static_ok = bool(static.get("static_failed"))  # 失败才算这项过
        rec_ok = bool(rec.get("ok"))
        key_ok = bool(keys.get("ok"))
        sample_ok = static_ok and rec_ok and key_ok and bool(dyn.get("ok"))
        all_ok = all_ok and sample_ok
        rows.append(
            [
                sid,
                "过" if static_ok else "否",
                "过" if rec_ok else "否",
                "过" if key_ok else "否",
                "过" if sample_ok else "否",
            ]
        )
        details.append(
            f"{sid}：静态失败面={'是' if static_ok else '否'}；"
            f"还原={'齐' if rec_ok else '不齐'}；关键点={'齐' if key_ok else '缺'}"
        )
        # 每个样本的动态迹包都盖了同一拨号的权威章；合取报告据此写明胜出链
        winner_rows.append(
            (sid, dyn.get("winner_chain"), dyn.get("winner_label"), dyn.get("winner_arm"))
        )

    report_lines = [
        "抽取合取报告",
        f"总评：{'通过' if all_ok else '未通过'}",
        *details,
    ]
    out = view(
        "抽取合取",
        f"覆盖 {len(ids)} 份样本，总评{'通过' if all_ok else '未通过'}",
        lines=lines_of(*report_lines),
        table_data=table(["样本", "静态必失败", "荷载还原", "关键点", "样本总评"], rows),
    )
    ready, reason = surface_ready()
    all_ok = all_ok and ready
    report_lines.append("裁决面：" + ("就绪" if ready else "未就绪") + "（" + reason + "）")

    winner_fields: dict = {}
    if ready and winner_rows and winner_rows[0][1]:
        # 拨号全局唯一：各样本胜出链必然同臂；逐样本列出，合取报告可核胜出方
        w_chain, w_label, w_arm = winner_rows[0][1], winner_rows[0][2], winner_rows[0][3]
        per_sample = "、".join(
            f"{sid}→{label or chain or '-'}" for sid, chain, label, _ in winner_rows
        )
        report_lines.append(
            f"胜出链：{w_label or w_chain}（{w_arm}）——合取与动态迹页/荷载还原共用同一份裁决；"
            f"冲突时 winner-only，对照链仅作对照，不覆盖、不并拼。各样本同裁：{per_sample}"
        )
        winner_fields = {
            "policy_applied": True,
            "active_arm": w_arm,
            "active_label": w_label,
            "winner_arm": w_arm,
            "winner_label": w_label,
            "winner_chain": w_chain,
        }

    out.update(
        {
            "ok": all_ok,
            "report": "\n".join(report_lines),
            "sample_ids": ids,
            "policy_ready": ready,
            "policy_reason": reason,
            **winner_fields,
        }
    )
    # 附带首份失败对照方便观测
    if ids:
        out["contrast"] = compare_paths(ids[0])
    return out
