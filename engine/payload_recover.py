"""荷载还原：从动态迹拼出正文，并与期望对读。"""

from __future__ import annotations

from engine.catalog import get_sample, load_expected
from engine.dynamic_trace import run_dynamic
from engine.present import lines_of, table, view
from engine.authority import stamp_current


def recover(sample_id: str, dynamic: dict | None = None) -> dict:
    meta = get_sample(sample_id)
    expected = load_expected(sample_id)
    dyn = dynamic if dynamic is not None else run_dynamic(sample_id)
    got = (dyn.get("payload") or "").strip()
    want = (expected.get("payload_text") or "").strip()
    match = bool(got) and got == want

    summary = (
        f"{meta['name']} 荷载还原{'一致' if match else '不一致'}；"
        f"得到长度 {len(got)}，期望长度 {len(want)}"
    )
    out = view(
        "荷载还原",
        summary,
        lines=lines_of(
            f"还原正文：{got or '（空）'}",
            f"期望正文：{want or '（空）'}",
            "来源：动态调试迹中的 PAYLOAD 行",
        ),
        table_data=table(
            ["项", "内容"],
            [
                ["样本", meta["name"]],
                ["是否一致", "是" if match else "否"],
                ["动态阶段数", str(len(dyn.get("events") or []))],
            ],
        ),
    )
    out.update({"ok": match, "sample_id": sample_id, "got": got, "want": want, "dynamic": dyn, "policy_applied": False, "active_arm": None})
    out["_base_lines"] = list(out["lines"])
    # 拨号已选时：用双链裁决的胜出链正文覆盖交付，并盖同一权威戳记；
    # 未选拨号时保持原单链还原结果（peer 稳定 / 基线行为不许改）。
    return stamp_current(out)
