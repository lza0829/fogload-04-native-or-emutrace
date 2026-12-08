"""裁决臂 trace_prefer_native：冲突时认本地调试迹。

仿真迹只作对照，不能覆盖本地链；本地链冲突段整段交付，
页面高亮与荷载还原共用 authority 同一份裁决。
"""

from __future__ import annotations

from typing import Any

from engine.authority import apply_policy_for

ARM = "trace_prefer_native"


def apply(bundle: dict[str, Any]) -> dict[str, Any]:
    return apply_policy_for(bundle, ARM)
