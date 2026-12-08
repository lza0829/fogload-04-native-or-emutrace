"""双链同时采集 + 多轮对拍编排（迹页与还原页口径一致性的后端支撑）。

每一轮都重新跑一次「本地调试迹 + 用户态仿真迹」的同轮采集，
用指定裁决臂独立裁决；多轮之间交付正文/胜出链必须稳定。
"""

from __future__ import annotations

from typing import Any

from engine.authority import arm_label, current_arm
from engine.dualtrace import DEFAULT_ARM, adjudicate
from engine.dynamic_trace import run_dynamic
from engine.present import lines_of, table, view


def _fingerprint(body: str, limit: int = 34) -> str:
    body = body or ""
    return f"{body[:limit]}…（{len(body)}字）" if len(body) > limit else f"{body}（{len(body)}字）"


def run_live_rounds(sample_id: str, rounds: int = 3, arm: str | None = None) -> dict[str, Any]:
    arm = arm or current_arm() or DEFAULT_ARM
    rounds = max(1, min(int(rounds or 1), 12))

    rows: list[list[str]] = []
    verdicts: list[dict[str, Any]] = []
    run_ids: list[str] = []
    for i in range(1, rounds + 1):
        dyn = run_dynamic(sample_id)  # 同轮已采集 native+emu 双链
        traces = dyn.get("_chain_traces")
        if traces is None:
            from engine.dualtrace import empty_trace, parse_trace_file

            traces = {
                "native": parse_trace_file(dyn.get("trace_path"), "native") if dyn.get("trace_path") else empty_trace("native", "无迹"),
                "emu": parse_trace_file(dyn.get("emu_trace_path"), "emu") if dyn.get("emu_trace_path") else empty_trace("emu", "无迹"),
            }
        v = adjudicate(traces["native"], traces["emu"], arm, case_id=sample_id, round_no=i)
        verdicts.append(v)
        run_ids.append(str(dyn.get("run_id") or "-"))
        state = "一致" if v["consistent"] else ("冲突" if v["has_conflict"] else "缺口")
        rows.append(
            [
                str(i),
                str(dyn.get("run_id") or "-"),
                v["winner_label"],
                _fingerprint(v["payload_stripped"]),
                str(len(v["conflicts"])),
                state,
            ]
        )

    first = verdicts[0]
    stable = all(
        v["payload"] == first["payload"]
        and v["winner_chain"] == first["winner_chain"]
        and v["consistent"] == first["consistent"]
        for v in verdicts[1:]
    )
    all_delivered = all(bool(v["payload_stripped"]) for v in verdicts)
    label = arm_label(arm)

    out = view(
        "双链多轮对拍",
        f"{sample_id} 连续 {rounds} 轮双链同采；裁决臂={label}；"
        f"多轮交付{'稳定一致' if stable else '发生漂移'}；"
        f"每轮胜出正文均非空：{'是' if all_delivered else '否'}。",
        lines=lines_of(
            f"裁决口径：{label}（{arm}）；每轮 native/emu 同时采集、独立裁决。",
            "对拍表与荷载还原共用同一裁决内核；切臂后重跑，正文与胜出标记一起改口。",
            f"首轮胜出交付：{first['payload'] or '（空）'}",
            "环形缓冲/标记行等噪声只登记不并拼；残片缺口按胜出链空交，裁决不崩。",
        ),
        table_data=table(["轮次", "运行编号", "胜出链", "交付正文摘录", "冲突段数", "判定"], rows),
    )
    out.update(
        {
            "ok": stable and all_delivered,
            "stable": stable,
            "arm": arm,
            "winner_arm": arm,
            "winner_label": label,
            "winner_chain": first["winner_chain"],
            "has_conflict": first["has_conflict"],
            "consistent": first["consistent"],
            "round_count": rounds,
            "run_ids": run_ids,
            "rounds": [
                {
                    "round": v["round"],
                    "verdict_id": v["verdict_id"],
                    "winner_chain": v["winner_chain"],
                    "payload": v["payload"],
                    "has_conflict": v["has_conflict"],
                    "consistent": v["consistent"],
                }
                for v in verdicts
            ],
        }
    )
    return out
