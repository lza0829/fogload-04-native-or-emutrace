"""裁决臂 trace_prefer_emu：冲突时认用户态仿真迹。

本地调试迹的冲突段整段作废、不得掺进交付；页面高亮的胜出列、
动态迹页标记与荷载还原正文必须是同一份 emu 裁决。
"""

from __future__ import annotations

from typing import Any

from engine.authority import apply_policy_for

ARM = "trace_prefer_emu"


def apply(bundle: dict[str, Any]) -> dict[str, Any]:
    return apply_policy_for(bundle, ARM)
