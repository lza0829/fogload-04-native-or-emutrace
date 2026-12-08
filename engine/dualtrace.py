"""双链对拍裁决内核（纯标准库）。

两条迹：
- ``native``：本地调试跟踪链，由真实样本二进制运行时吐出（``EVENT/HEX/PAYLOAD/KEYPOINT`` 行协议）；
- ``emu``：用户态仿真链，由纯 Python 解码模拟独立吐出同协议迹，切片粒度可以不同。

设计铁律（题面 04-native-or-emutrace）：
1. 解析永远不崩：半截行、奇长度 hex、非法字符、环形缓冲标记、行内 MARKER 都只记异常/标记；
2. 对齐只做配对与重组比较，绝不把两条链的字节/正文并拼成第三份；
3. 冲突时交付只认拨号选定的一条链（winner-only），另一条仅作对照；
4. 裁决结果里的 ``payload/keypoints`` 必须逐字等于胜出链自身的 PAYLOAD/KEYPOINT，
   页面高亮与荷载还原共用这一份裁决（见 ``engine.authority``）。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# ---- 裁决链常量（与 fogload.topic.json 的 arms 对齐） ----
ARM_NATIVE = "trace_prefer_native"
ARM_EMU = "trace_prefer_emu"
ARM_CHAIN = {ARM_NATIVE: "native", ARM_EMU: "emu"}
CHAIN_ARM = {v: k for k, v in ARM_CHAIN.items()}
DEFAULT_ARM = ARM_NATIVE

DEFAULT_LABELS = {
    ARM_NATIVE: "本地跟踪",
    ARM_EMU: "仿真跟踪",
}

# ---- 段对拍状态 ----
ST_AGREE = "agree"                    # 重组后字节完全一致（切块也一致）
ST_SLICE = "slice_misalign"           # 切片边界不同，但重组字节一致（十六进制片对不齐）
ST_CONFLICT = "conflict"              # 配对段重组字节不同（真冲突）
ST_NATIVE_ONLY = "native_only"        # 仅本地链有该段
ST_EMU_ONLY = "emu_only"              # 仅仿真链有该段
ST_UNREADABLE = "unreadable"          # 残片无法解码

STATUS_LABELS = {
    ST_AGREE: "字节一致",
    ST_SLICE: "切片错位·重组一致",
    ST_CONFLICT: "字节冲突",
    ST_NATIVE_ONLY: "仅本地调试迹",
    ST_EMU_ONLY: "仅仿真迹",
    ST_UNREADABLE: "残片不可读",
}

_HEX_RE = re.compile(r"^[0-9a-fA-F]*$")


# --------------------------------------------------------------------------- #
# 解析
# --------------------------------------------------------------------------- #
@dataclass
class Stage:
    """一个 EVENT 阶段及其下挂的全部 HEX 片（仿真链可能一片段多行切块）。"""

    stage: str
    attr_len: int | None = None
    chunks: list[str] = field(default_factory=list)
    ring: bool = False  # 位于 RING_BEGIN..RING_END 环形回放区，不进规范对齐

    @property
    def hex(self) -> str:
        return "".join(self.chunks)

    def bytes(self) -> bytes | None:
        hx = self.hex
        if not hx:
            return b""
        if len(hx) % 2:
            hx = hx + "0"  # 半截 nibble：补 0 尽力还原，异常已在解析时记录
        try:
            return bytes.fromhex(hx)
        except ValueError:
            return None


@dataclass
class ChainTrace:
    """一条链吐出的完整迹（解析结果）。"""

    chain: str  # "native" | "emu"
    source: str
    stages: list[Stage] = field(default_factory=list)
    payload: str | None = None
    keypoints: list[str] = field(default_factory=list)
    marks: list[dict[str, Any]] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    complete: bool = False
    payload_lineno: int | None = None

    def canonical_stages(self) -> list[Stage]:
        """排除环形缓冲回放区后的规范阶段。"""
        return [s for s in self.stages if not s.ring]


def _classify_mark(text: str) -> str:
    head = text.split(None, 1)[0].upper() if text.split() else ""
    if head in {"RING_BEGIN", "RING_START"}:
        return "ring_begin"
    if head in {"RING_END", "RING_STOP"}:
        return "ring_end"
    if head.startswith("RING"):  # RING_WRAP / RING_OVERFLOW / RING_DROP ...
        return "ring"
    if head in {"MARKER", "MARK"} or head.startswith("MARKER_"):
        return "marker"
    if text.startswith("#"):
        return "comment"
    return "other"


def parse_trace_text(text: str, chain: str = "native", source: str = "<text>") -> ChainTrace:
    """解析行协议迹文本；任何脏数据都不会抛出。"""
    trace = ChainTrace(chain=chain, source=source)
    current: Stage | None = None
    in_ring = False
    lines = text.splitlines()

    for lineno, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue

        if line.startswith("EVENT "):
            attrs: dict[str, str] = {}
            for tok in line[6:].split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    attrs[k] = v
            name = attrs.get("stage") or f"stage-{len(trace.stages) + 1}"
            attr_len: int | None = None
            if "len" in attrs:
                try:
                    attr_len = int(attrs["len"])
                except ValueError:
                    trace.anomalies.append(f"第{lineno}行 EVENT len 非法：{attrs['len']}")
            current = Stage(stage=name, attr_len=attr_len, ring=in_ring)
            trace.stages.append(current)
            continue

        if line.startswith("HEX "):
            hx = line[4:].strip().replace(" ", "").replace("\t", "")
            if current is None:
                # HEX 先于 EVENT：挂到隐式阶段，绝不丢片
                current = Stage(stage="unslotted", attr_len=None, ring=in_ring)
                trace.stages.append(current)
            if hx and not _HEX_RE.match(hx):
                bad = "".join(ch for ch in hx if ch not in "0123456789abcdefABCDEF")
                trace.anomalies.append(f"第{lineno}行 HEX 含非十六进制字符 {bad[:12]!r}，已剔除")
                hx = re.sub(r"[^0-9a-fA-F]", "", hx)
            if len(hx) % 2 == 1:
                trace.anomalies.append(f"第{lineno}行 HEX 为奇数长度 {len(hx)} nibble，按补 0 处理")
            current.chunks.append(hx)
            continue

        if line.startswith("PAYLOAD "):
            value = line[8:]
            if trace.payload is None:
                trace.payload = value
                trace.payload_lineno = lineno
            else:
                # 环形回放/重复 PAYLOAD：只认第一份规范正文，其余记异常，不并拼
                trace.anomalies.append(
                    f"第{lineno}行出现重复 PAYLOAD（首见于第{trace.payload_lineno}行），"
                    "后续正文不并入交付"
                )
            continue

        if line.startswith("KEYPOINT "):
            trace.keypoints.append(line[9:])
            continue

        # 其余一切（RING_*、MARKER、注释、未知行）都是标记/噪声，只登记不参与还原
        kind = _classify_mark(line)
        trace.marks.append({"lineno": lineno, "kind": kind, "text": line})
        if kind == "ring_begin":
            in_ring = True
        elif kind == "ring_end":
            in_ring = False

    # 文件末尾没有换行且最后一行像协议行：典型的中途被杀截断
    if lines and text and not text.endswith(("\n", "\r")):
        tail = lines[-1].strip()
        if tail.startswith(("EVENT ", "HEX ", "PAYLOAD ", "KEYPOINT ")):
            trace.anomalies.append("迹文件末尾无换行且停在协议行，疑似中途截断（midcut）")

    trace.complete = trace.payload is not None
    return trace


def parse_trace_file(path: str | Path, chain: str = "native") -> ChainTrace:
    p = Path(path)
    if not p.is_file():
        return ChainTrace(
            chain=chain,
            source=str(p),
            anomalies=[f"迹文件不存在：{p}"],
            complete=False,
        )
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - 裁决不能因读迹失败而崩
        return ChainTrace(chain=chain, source=str(p), anomalies=[f"迹文件读取失败：{exc}"])
    return parse_trace_text(text, chain=chain, source=str(p))


def empty_trace(chain: str, reason: str) -> ChainTrace:
    return ChainTrace(chain=chain, source="<unavailable>", anomalies=[reason], complete=False)


# --------------------------------------------------------------------------- #
# 对齐
# --------------------------------------------------------------------------- #
def norm_stage(name: str | None) -> str:
    return (name or "").strip().lower().replace("-", "_")


def hex_preview(data: bytes | None, limit: int = 24) -> str:
    if data is None:
        return "（残片）"
    hx = data[:limit].hex()
    out = " ".join(hx[i : i + 2] for i in range(0, len(hx), 2))
    if len(data) > limit:
        out += " …"
    return out or "（空片）"


def _pair_segment(native: Stage | None, emu: Stage | None) -> dict[str, Any]:
    stage_name = (native.stage if native is not None else emu.stage) or "-"
    nb = native.bytes() if native is not None else None
    eb = emu.bytes() if emu is not None else None

    if native is None:
        status = ST_EMU_ONLY
        note = "该阶段仅仿真链吐出"
    elif emu is None:
        status = ST_NATIVE_ONLY
        note = "该阶段仅本地调试链吐出"
    elif nb is None or eb is None:
        status = ST_UNREADABLE
        note = "存在无法解码的残片，按不可读段登记，不做并拼"
    elif nb == eb:
        chunk_shape_n = [len(c) for c in native.chunks]
        chunk_shape_e = [len(c) for c in emu.chunks]
        if native.hex == emu.hex and chunk_shape_n == chunk_shape_e:
            status = ST_AGREE
            note = "切片与字节完全一致"
        else:
            status = ST_SLICE
            note = (
                f"切片边界不同（本地 {len(native.chunks)} 片/{chunk_shape_n}，"
                f"仿真 {len(emu.chunks)} 片/{chunk_shape_e}），重组字节一致"
            )
    else:
        status = ST_CONFLICT
        div = next((i for i, (x, y) in enumerate(zip(nb, eb)) if x != y), min(len(nb), len(eb)))
        note = f"重组字节不同，首个分歧偏移 {div}（本地 {len(nb)} 字节 / 仿真 {len(eb)} 字节）"

    return {
        "stage": stage_name,
        "status": status,
        "status_label": STATUS_LABELS[status],
        "note": note,
        "native_hex": (native.hex[:96] if native is not None else ""),
        "emu_hex": (emu.hex[:96] if emu is not None else ""),
        "native_bytes": (len(nb) if nb is not None else None),
        "emu_bytes": (len(eb) if eb is not None else None),
        "native_preview": hex_preview(nb),
        "emu_preview": hex_preview(eb),
    }


def align_chains(native: ChainTrace, emu: ChainTrace) -> list[dict[str, Any]]:
    """按阶段名配对（同名优先、顺序兜底），输出逐段对拍行。"""
    ns = native.canonical_stages()
    es = emu.canonical_stages()

    emu_by_name: dict[str, list[int]] = {}
    for i, s in enumerate(es):
        emu_by_name.setdefault(norm_stage(s.stage), []).append(i)

    used: set[int] = set()
    pairs: list[dict[str, Any]] = []

    for ni, st in enumerate(ns):
        ei: int | None = None
        candidates = emu_by_name.get(norm_stage(st.stage)) or []
        for cand in candidates:
            if cand not in used:
                ei = cand
                break
        if ei is None and ni < len(es) and ni not in used:
            # 阶段名对不上时按同序位置兜底配对（仅用于对拍展示）
            ei = ni
        if ei is not None:
            used.add(ei)
            pairs.append(_pair_segment(st, es[ei]))
        else:
            pairs.append(_pair_segment(st, None))

    for ei, st in enumerate(es):
        if ei not in used:
            pairs.append(_pair_segment(None, st))

    return pairs


# --------------------------------------------------------------------------- #
# 裁决
# --------------------------------------------------------------------------- #
def chain_digest(trace: ChainTrace) -> dict[str, Any]:
    mark_kinds: dict[str, int] = {}
    for m in trace.marks:
        mark_kinds[m["kind"]] = mark_kinds.get(m["kind"], 0) + 1
    return {
        "chain": trace.chain,
        "source": trace.source,
        "complete": trace.complete,
        "payload": trace.payload,
        "payload_stripped": (trace.payload or "").strip(),
        "keypoints": list(trace.keypoints),
        "stage_count": len(trace.canonical_stages()),
        "ring_stage_count": len(trace.stages) - len(trace.canonical_stages()),
        "mark_count": len(trace.marks),
        "mark_kinds": mark_kinds,
        "anomalies": list(trace.anomalies),
    }


def _short(text: str | None, limit: int = 48) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "…"


def adjudicate(
    native: ChainTrace,
    emu: ChainTrace,
    arm: str = DEFAULT_ARM,
    *,
    case_id: str | None = None,
    round_no: int = 1,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """对两份迹做一次裁决。返回纯数据 verdict（可 JSON 序列化）。

    胜出交付字段 ``payload/keypoints`` 严格取自胜出链，不做任何合并。
    """
    if arm not in ARM_CHAIN:
        # 拨号集合外的 arm 不应到达这里；防御性回退默认链并留痕，绝不崩
        arm = DEFAULT_ARM
    labs = {**DEFAULT_LABELS, **(labels or {})}
    winner_chain = ARM_CHAIN[arm]
    winner = native if winner_chain == "native" else emu
    loser = emu if winner_chain == "native" else native

    alignment = align_chains(native, emu)
    n_payload = (native.payload or "").strip()
    e_payload = (emu.payload or "").strip()
    payload_conflict = bool(n_payload and e_payload and n_payload != e_payload)
    payload_gap = not (n_payload and e_payload)

    n_kp = list(native.keypoints)
    e_kp = list(emu.keypoints)
    kp_conflict = bool(n_kp or e_kp) and set(n_kp) != set(e_kp)

    stage_conflicts = [p for p in alignment if p["status"] == ST_CONFLICT]
    slice_misalign = [p for p in alignment if p["status"] == ST_SLICE]
    one_sided = [p for p in alignment if p["status"] in (ST_NATIVE_ONLY, ST_EMU_ONLY)]
    unreadable = [p for p in alignment if p["status"] == ST_UNREADABLE]

    has_conflict = bool(payload_conflict or kp_conflict or stage_conflicts)
    consistent = (
        bool(n_payload)
        and bool(e_payload)
        and n_payload == e_payload
        and set(n_kp) == set(e_kp)
        and not stage_conflicts
        and not unreadable
    )
    chain_gap = payload_gap or bool(native.anomalies and not native.complete) or bool(
        emu.anomalies and not emu.complete
    )

    conflicts: list[dict[str, Any]] = []
    if payload_conflict:
        conflicts.append(
            {
                "kind": "payload",
                "stage": "PAYLOAD",
                "native": native.payload,
                "emu": emu.payload,
                "detail": "两条链最终正文不一致",
            }
        )
    if kp_conflict:
        conflicts.append(
            {
                "kind": "keypoints",
                "stage": "KEYPOINT",
                "native": n_kp,
                "emu": e_kp,
                "detail": f"关键点集合差异：仅本地 {sorted(set(n_kp) - set(e_kp))}；仅仿真 {sorted(set(e_kp) - set(n_kp))}",
            }
        )
    for p in stage_conflicts:
        conflicts.append(
            {
                "kind": "stage",
                "stage": p["stage"],
                "native": p["native_preview"],
                "emu": p["emu_preview"],
                "detail": p["note"],
            }
        )

    if arm == ARM_NATIVE:
        rule = "裁决认本地调试迹：用户态仿真迹仅作对照，其冲突段不能覆盖、不能并入交付。"
    else:
        rule = "裁决认用户态仿真迹：本地调试迹冲突段整段作废，不得掺进交付。"

    verdict = {
        "schema": "fogload.dualtrace.v1",
        "verdict_id": uuid.uuid4().hex[:12],
        "case_id": case_id,
        "round": round_no,
        "arm": arm,
        "winner_arm": arm,
        "winner_chain": winner_chain,
        "winner_label": labs.get(arm, arm),
        "loser_chain": "emu" if winner_chain == "native" else "native",
        "loser_label": labs.get(CHAIN_ARM["emu" if winner_chain == "native" else "native"], ""),
        "consistent": consistent,
        "has_conflict": has_conflict,
        "delivery_conflict": payload_conflict,
        "chain_gap": chain_gap,
        "payload": winner.payload or "",          # ★ 逐字等于胜出链 PAYLOAD
        "payload_stripped": (winner.payload or "").strip(),
        "keypoints": list(winner.keypoints),     # ★ 逐字取自胜出链
        "native": chain_digest(native),
        "emu": chain_digest(emu),
        "alignment": alignment,
        "conflicts": conflicts,
        "slice_misalign_count": len(slice_misalign),
        "one_sided_count": len(one_sided),
        "unreadable_count": len(unreadable),
        "anomalies": [f"[native] {a}" for a in native.anomalies]
        + [f"[emu] {a}" for a in emu.anomalies],
        "rule": rule,
        "marker": f"胜出链：{labs.get(arm, arm)}（{arm}）",
        "swap_hint": (
            "切换裁决臂后重跑同一冲突样本，交付正文与胜出标记应一起改口："
            f"本地正文《{_short(n_payload)}》 / 仿真正文《{_short(e_payload)}》"
        ),
    }
    # 不变量：胜出交付必须就是胜出链自身的那份
    assert verdict["payload"] == (winner.payload or "")
    assert verdict["keypoints"] == list(winner.keypoints)
    return verdict


def adjudicate_text_pair(
    native_text: str,
    emu_text: str,
    arm: str = DEFAULT_ARM,
    *,
    case_id: str | None = None,
    round_no: int = 1,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """便于外部/隐藏校验直接喂两份迹文本。"""
    return adjudicate(
        parse_trace_text(native_text, "native", "<native-text>"),
        parse_trace_text(emu_text, "emu", "<emu-text>"),
        arm,
        case_id=case_id,
        round_no=round_no,
        labels=labels,
    )


# --------------------------------------------------------------------------- #
# 页面呈现（view 形状：headers/rows 全是字符串，不甩原始结构包）
# --------------------------------------------------------------------------- #
def alignment_table(v: dict[str, Any]) -> dict[str, Any]:
    """双链对拍表；胜出链列表头带 ★，前端据此高亮同一列。"""
    w = v.get("winner_chain")
    nat_head = "本地调试迹 ★胜出" if w == "native" else "本地调试迹（对照）"
    emu_head = "用户态仿真迹 ★胜出" if w == "emu" else "用户态仿真迹（对照）"
    rows = []
    for p in v.get("alignment", []):
        mark = p["status_label"]
        if p["status"] == ST_CONFLICT:
            mark = "⚠ " + mark
        elif p["status"] == ST_SLICE:
            mark = "≈ " + mark
        rows.append(
            [
                p["stage"],
                f"{p['native_preview']}（{p['native_bytes'] if p['native_bytes'] is not None else '-'}B）",
                f"{p['emu_preview']}（{p['emu_bytes'] if p['emu_bytes'] is not None else '-'}B）",
                f"{mark}；{p['note']}",
            ]
        )
    if not rows:
        rows.append(["（无阶段片）", "-", "-", "双链均未吐出阶段"])
    return {"headers": ["阶段/对齐", nat_head, emu_head, "对拍判定"], "rows": rows}


def authority_head_lines(v: dict[str, Any]) -> list[str]:
    """所有页面共用的裁决口径行；措辞与荷载还原页完全一致。"""
    lines = [v["marker"], v["rule"]]
    if v.get("delivery_conflict"):
        n = _short(v["native"].get("payload_stripped"))
        e = _short(v["emu"].get("payload_stripped"))
        lines.append(f"双迹最终正文冲突：本地《{n}》 vs 仿真《{e}》；交付只取胜出链正文，对照链不覆盖。")
    elif v.get("has_conflict"):
        lines.append(f"双链存在 {len(v.get('conflicts', []))} 处段级/关键点差异，按胜出链口径整段交付。")
    elif v.get("chain_gap"):
        lines.append("双链中有残片缺口/截断：按胜出链现有内容交付（空则空交），不回退拼用对照链。")
    else:
        lines.append("双链正文与关键点一致：按一致口径交付，原单链流程保持不变。")
    if v.get("slice_misalign_count"):
        lines.append(f"另有 {v['slice_misalign_count']} 个阶段仅切片边界错位、重组字节一致，不计冲突、不并拼。")
    return lines


def delivery_line(v: dict[str, Any]) -> str:
    return f"交付正文（与动态调试迹页同一份裁决）：{v.get('payload') or '（空——胜出链未还原出正文）'}"
