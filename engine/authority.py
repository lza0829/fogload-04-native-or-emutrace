"""裁决权威层：拨号选链 -> 对一份双链迹做唯一裁决 -> 改写各观测包。

关键 invariant（题面红线）：
- 动态调试迹页展示的胜出链、荷载还原交付的正文、关键点取数，都来自
  ``apply_policy_for`` 对同一个 verdict 的改写；页面表头 ★ 列与
  ``winner_chain`` 字段同源，禁止页上高亮本地、还原却按仿真交卷。
- 未选定拨号时 ``stamp_current`` 原样返回包，保持原单链基线行为不变
  （peer 样本稳定、无 dial 的直接调用不受影响）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.dial_store import read_dial, topic
from engine.dualtrace import (
    ARM_CHAIN,
    ARM_NATIVE,
    DEFAULT_ARM,
    alignment_table,
    adjudicate,
    authority_head_lines,
    delivery_line,
    empty_trace,
    parse_trace_file,
)
from engine.present import table

# --------------------------------------------------------------------------- #
# 拨号
# --------------------------------------------------------------------------- #
def listed_arms() -> list[str]:
    return list((topic().get("arms") or []))


def arm_label(arm: str | None) -> str:
    labels = topic().get("labels") or {}
    if arm and arm in labels:
        return str(labels[arm])
    return {"trace_prefer_native": "本地跟踪", "trace_prefer_emu": "仿真跟踪"}.get(arm or "", arm or "未选定")


def current_arm() -> str | None:
    """当前拨号且在可选集合内的臂；否则 None（调用方走原单链基线）。"""
    arm = read_dial().get("arm")
    arms = listed_arms()
    if arm and arm in arms and arm in ARM_CHAIN:
        return arm
    return None


# --------------------------------------------------------------------------- #
# 从任意 bundle 还原双链迹并裁决
# --------------------------------------------------------------------------- #
def _traces_from(bundle: dict[str, Any]) -> tuple[Any, Any] | None:
    traces = bundle.get("_chain_traces")
    if isinstance(traces, dict) and traces.get("native") is not None and traces.get("emu") is not None:
        return traces["native"], traces["emu"]
    dyn = bundle.get("dynamic")
    if isinstance(dyn, dict):
        return _traces_from(dyn)
    return None


def _traces_from_paths(bundle: dict[str, Any]) -> tuple[Any, Any] | None:
    tp = bundle.get("trace_path")
    if not tp:
        return None
    native = parse_trace_file(tp, chain="native")
    emu_path = bundle.get("emu_trace_path")
    if not emu_path:
        emu_path = str(Path(tp).with_suffix(".emu.trace"))
    emu = parse_trace_file(emu_path, chain="emu")
    return native, emu


def resolve_verdict(bundle: dict[str, Any], arm: str) -> dict[str, Any]:
    traces = _traces_from(bundle)
    if traces is None:
        traces = _traces_from_paths(bundle)
    if traces is None:
        # 兜底：没有携带双链（例如外部直接构造的视图）。不重新跑样本，
        # 用空迹裁决，保证改写流程不崩。
        sid = bundle.get("sample_id") or "<bundle>"
        traces = (
            empty_trace("native", f"裁决包 {sid} 未携带本地调试迹"),
            empty_trace("emu", f"裁决包 {sid} 未携带仿真迹"),
        )
    native, emu = traces
    labels = topic().get("labels") or {}
    return adjudicate(native, emu, arm, case_id=bundle.get("case_id"), labels=labels)


# --------------------------------------------------------------------------- #
# 包类型识别与改写
# --------------------------------------------------------------------------- #
def _kind(bundle: dict[str, Any]) -> str:
    if isinstance(bundle.get("missing"), list) and isinstance(bundle.get("got"), list):
        return "keypoints"
    if isinstance(bundle.get("got"), str) and "want" in bundle:
        return "recover"
    if "events" in bundle and "trace_path" in bundle:
        return "dynamic"
    if "slice_count" in bundle:
        return "slices"
    if "dynamic_ok" in bundle and "recover_ok" in bundle:
        return "contrast"
    return "generic"


def _sample_name(sample_id: str | None) -> str:
    if not sample_id:
        return "样本"
    try:
        from engine.catalog import get_sample

        return str(get_sample(sample_id).get("name") or sample_id)
    except Exception:  # noqa: BLE001
        return sample_id


def _expected_payload(sample_id: str | None) -> str:
    if not sample_id:
        return ""
    try:
        from engine.catalog import load_expected

        return str(load_expected(sample_id).get("payload_text") or "")
    except Exception:  # noqa: BLE001
        return ""


def _expected_keypoints(sample_id: str | None) -> list[str]:
    if not sample_id:
        return []
    try:
        from engine.catalog import load_expected

        return list(load_expected(sample_id).get("keypoints") or [])
    except Exception:  # noqa: BLE001
        return []


def _rewrite_dynamic(b: dict[str, Any], v: dict[str, Any], label: str) -> None:
    base = list(b.get("_base_lines") or b.get("lines") or [])
    base = [ln for ln in base if not str(ln).startswith("关键点动态出现：")]
    b["payload"] = v["payload"]
    b["keypoints"] = list(v["keypoints"])
    b["ok"] = bool(v["payload"].strip())
    b["table"] = alignment_table(v)
    b["lines"] = [
        *base,
        *authority_head_lines(v),
        f"胜出链关键点（仅取胜出链）：{'、'.join(v['keypoints']) if v['keypoints'] else '无'}",
        delivery_line(v),
    ]
    b["summary"] = (
        f"{b.get('title', '动态调试迹')} 运行编号 {b.get('run_id') or '-'}；"
        f"裁决胜出链={label}；"
        + ("双链一致" if v["consistent"] else (f"双链冲突 {len(v['conflicts'])} 处" if v["has_conflict"] else "双链存在缺口"))
        + f"；交付正文 {len(v['payload_stripped'])} 字。"
    )


def _rewrite_recover(b: dict[str, Any], v: dict[str, Any], label: str) -> None:
    sid = b.get("sample_id")
    name = _sample_name(sid)
    want = str(b.get("want") or _expected_payload(sid))
    want_s = want.strip()
    got = v["payload_stripped"]
    match = bool(got) and got == want_s
    b["got"] = got
    b["want"] = want
    b["ok"] = match
    b["table"] = table(
        ["项", "内容"],
        [
            ["样本", name],
            ["裁决胜出链", f"{label}（{v['winner_arm']}）"],
            ["双链判定", "一致" if v["consistent"] else (f"冲突 {len(v['conflicts'])} 处" if v["has_conflict"] else "缺口"),],
            ["还原对齐期望", "是" if match else "否"],
            ["裁决编号", v["verdict_id"]],
        ],
    )
    b["lines"] = [
        f"还原正文·胜出链 {label}：{got or '（空）'}",
        f"期望正文：{want_s or '（空）'}",
        *authority_head_lines(v),
        "权威口径：荷载还原与动态调试迹页共用同一份双链裁决；页上高亮哪条链，还原就按哪条链交卷。",
    ]
    b["summary"] = (
        f"{name} 荷载还原（裁决：{label}）{'一致' if match else '不一致'}；"
        f"得到长度 {len(got)}，期望长度 {len(want_s)}"
    )


def _rewrite_keypoints(b: dict[str, Any], v: dict[str, Any], label: str) -> None:
    sid = b.get("sample_id")
    name = _sample_name(sid)
    want = _expected_keypoints(sid)
    got = list(v["keypoints"])
    missing = [k for k in want if k not in got]
    extra = [k for k in got if k not in want]
    b["got"] = got
    b["missing"] = missing
    b["ok"] = not missing
    rows = [[k, "命中（胜出链）"] for k in want]
    rows += [[k, "多余（胜出链）"] for k in extra]
    b["table"] = table(["关键点", "结果"], rows or [["（无）", "-"]])
    b["lines"] = [
        *authority_head_lines(v),
        f"胜出链关键点（仅取胜出链）：{'、'.join(got) if got else '无'}",
        f"缺失：{'、'.join(missing) if missing else '无'}",
        f"多余：{'、'.join(extra) if extra else '无'}",
    ]
    b["summary"] = (
        f"{name} 关键点对读（裁决：{label}）：期望 {len(want)}，命中 {len(want) - len(missing)}，"
        f"缺失 {len(missing)}，多余 {len(extra)}"
    )


def _rewrite_slices(b: dict[str, Any], v: dict[str, Any], label: str) -> None:
    base = list(b.get("_base_lines") or b.get("lines") or [])
    b["table"] = alignment_table(v)
    b["slice_count"] = len(v["alignment"])
    b["lines"] = [
        *base,
        *authority_head_lines(v),
        "切片口径：阶段片按阶段名配对、重组后比较；切块边界不同但字节一致记为「切片错位·重组一致」，"
        "绝不把两条链的片并成一份。",
    ]
    b["summary"] = (
        f"{b.get('title', '内存切片')}：共整理 {len(v['alignment'])} 个对拍阶段；"
        f"裁决胜出链={label}，切片表高亮同一链列。"
    )


def _rewrite_contrast(b: dict[str, Any], v: dict[str, Any], label: str) -> None:
    b["lines"] = [*(b.get("lines") or []), *authority_head_lines(v)]
    b["summary"] = f"{b.get('summary', '')} 双链裁决胜出：{label}。".strip()


_REWRITERS = {
    "dynamic": _rewrite_dynamic,
    "recover": _rewrite_recover,
    "keypoints": _rewrite_keypoints,
    "slices": _rewrite_slices,
    "contrast": _rewrite_contrast,
}


def apply_policy_for(bundle: dict[str, Any], arm: str) -> dict[str, Any]:
    """按指定裁决臂改写 bundle（policy handler 的统一核心）。"""
    if arm not in ARM_CHAIN:
        arm = DEFAULT_ARM
    b = dict(bundle)  # 不改调用方原 dict 的引用关系之外的东西；嵌套对象仍共享
    label = arm_label(arm)
    v = resolve_verdict(b, arm)

    # 权威戳记：页面与还原都读这一组字段
    b["dual"] = v
    b["verdict"] = v
    b["active_arm"] = arm
    b["active_label"] = label
    b["policy_applied"] = True
    b["winner_arm"] = arm
    b["winner_label"] = label
    b["winner_chain"] = v["winner_chain"]
    b["has_conflict"] = v["has_conflict"]
    b["consistent"] = v["consistent"]
    b["chain_gap"] = v["chain_gap"]

    kind = _kind(b)
    rewriter = _REWRITERS.get(kind)
    if rewriter is not None:
        rewriter(b, v, label)
    else:
        b["lines"] = [*(b.get("lines") or []), *authority_head_lines(v)]
    return b


def stamp_current(bundle: dict[str, Any]) -> dict[str, Any]:
    """分析模块收尾调用：拨号已选则按当前臂落裁决；未选则保持原基线包。"""
    arm = current_arm()
    if not arm:
        return bundle
    return apply_policy_for(bundle, arm)
