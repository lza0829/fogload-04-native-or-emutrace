#!/usr/bin/env python3
"""生成 fixtures/dualtrace/cases 下的双链对拍样本库。

每个用例一个目录，含 native.trace（本地调试迹）与 emu.trace（用户态仿真迹），
行协议与 samples 自带样本完全一致（EVENT/HEX/PAYLOAD/KEYPOINT）。
另外写 cases.json 清单，供 engine.dualtrace_cases 与多轮校验脚本读取。

运行：python3 harness/build_dualtrace_cases.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "fixtures" / "dualtrace" / "cases"


def hx(text: str | bytes) -> str:
    if isinstance(text, str):
        text = text.encode("ascii")
    return text.hex()


def event(stage: str, buf: bytes) -> str:
    return f"EVENT stage={stage} len={len(buf)}\n"


def hex_rows(buf: bytes, chunk: int | None = None) -> str:
    """chunk=None：整片一行（本地 C 转储风格）；否则按 chunk 字节切块多行。"""
    if chunk is None:
        return f"HEX {buf.hex()}\n"
    out = []
    for i in range(0, len(buf), chunk):
        out.append(f"HEX {buf[i : i + chunk].hex()}")
    return "\n".join(out) + "\n"


def payload_line(body: str) -> str:
    return f"PAYLOAD {body}\n"


def keypoint_lines(keys: list[str]) -> str:
    return "".join(f"KEYPOINT {k}\n" for k in keys)


def write_case(cid: str, native: str, emu: str, meta: dict) -> dict:
    d = CASES_DIR / cid
    d.mkdir(parents=True, exist_ok=True)
    (d / "native.trace").write_text(native, encoding="utf-8")
    (d / "emu.trace").write_text(emu, encoding="utf-8")
    return {
        "id": cid,
        "dir": cid,
        "native_body": _first_payload(native),
        "emu_body": _first_payload(emu),
        **meta,
    }


def _first_payload(text: str) -> str | None:
    for line in text.splitlines():
        if line.startswith("PAYLOAD "):
            return line[8:]
    return None


def build_harbor_swap() -> dict:
    nb = "CT-HARBOR::native-authority-body-7f3a"
    eb = "CT-HARBOR::emu-authority-body-9c2d"
    probe = b"SLICE-ALIGN-PROBE-01"  # 两链同字节、不同切片粒度 -> 切片错位但一致
    native = (
        "MARKER note=case-start chain=native\n"
        + event("enter_main", bytes([b ^ 0x5A for b in nb.encode()]))
        + hex_rows(bytes([b ^ 0x5A for b in nb.encode()]))
        + event("hex_slice_probe", probe)
        + hex_rows(probe)
        + event("xor_decode", nb.encode())
        + hex_rows(nb.encode())
        + event("after_decode", nb.encode())
        + hex_rows(nb.encode())
        + payload_line(nb)
        + keypoint_lines(["harbor-clearance", "native-seal"])
    )
    emu = (
        event("enter_main", bytes([b ^ 0x5A for b in eb.encode()]))
        + hex_rows(bytes([b ^ 0x5A for b in eb.encode()]), chunk=9)
        + event("hex_slice_probe", probe)
        + hex_rows(probe, chunk=7)
        + event("xor_decode", eb.encode())
        + hex_rows(eb.encode(), chunk=9)
        + event("after_decode", eb.encode())
        + hex_rows(eb.encode(), chunk=9)
        + payload_line(eb)
        + keypoint_lines(["harbor-clearance", "emu-seal"])
    )
    return write_case(
        "ct-harbor-swap",
        native,
        emu,
        {
            "title": "港湾协议·双迹正文对调",
            "kind": "conflict",
            "description": "两链在 xor_decode/after_decode 段与最终正文分叉；切裁决臂后交付正文与胜出标记必须一起改口。",
            "check": {"native_token": "native-authority-body-7f3a", "emu_token": "emu-authority-body-9c2d"},
        },
    )


def build_segment_drift() -> dict:
    prefix = "CT-SEG::north-gate-pass-"
    nb_tail = "gate-pass-77"
    eb_tail = "gate-pass-78"
    nb = prefix + "77"
    eb = prefix + "78"
    seg_n = nb_tail.encode()
    seg_e = eb_tail.encode()
    native = (
        event("enter_main", prefix.encode()) + hex_rows(prefix.encode())
        + event("part_a", prefix.encode()) + hex_rows(prefix.encode())
        + event("part_b", seg_n) + hex_rows(seg_n)
        + event("merged", nb.encode()) + hex_rows(nb.encode())
        + payload_line(nb)
        + keypoint_lines(["north-gate", "pass-77"])
    )
    emu = (
        event("enter_main", prefix.encode()) + hex_rows(prefix.encode(), chunk=6)
        + event("part_a", prefix.encode()) + hex_rows(prefix.encode(), chunk=6)
        + event("part_b", seg_e) + hex_rows(seg_e, chunk=5)
        + event("merged", eb.encode()) + hex_rows(eb.encode(), chunk=10)
        + payload_line(eb)
        + keypoint_lines(["north-gate", "pass-78"])
    )
    return write_case(
        "ct-segment-drift",
        native,
        emu,
        {
            "title": "北门分段·末字节漂移",
            "kind": "conflict",
            "description": "分段延迟合并样本的末段差一个字节（77/78），对拍定位首个分歧偏移；只认胜出链整段。",
            "check": {"native_token": "pass-77", "emu_token": "pass-78", "diverge_offset": len(nb) - 2},
        },
    )


def build_ring_trap() -> dict:
    body = "CT-RING::clean-after-wrap-01"
    stale = b"stale-ring-00"
    native = (
        event("enter_main", body.encode()) + hex_rows(body.encode())
        + "RING_BEGIN capacity=4 seq=12\n"
        + event("ring_replay", stale) + hex_rows(stale)
        + "RING_WRAP seq=12 dropped=2\n"
        + "RING_END\n"
        + "MARKER note=ring-dump-is-not-authority\n"
        + event("after_decode", body.encode()) + hex_rows(body.encode())
        + payload_line(body)
        + keypoint_lines(["ring-clean"])
    )
    emu = (
        "MARKER winner=emu note=inline-marker-is-noise\n"
        + event("enter_main", body.encode()) + hex_rows(body.encode(), chunk=6)
        + event("after_decode", body.encode()) + hex_rows(body.encode(), chunk=6)
        + payload_line(body)
        + keypoint_lines(["ring-clean"])
    )
    return write_case(
        "ct-ring-trap",
        native,
        emu,
        {
            "title": "环形缓冲顶穿·标记行陷阱",
            "kind": "noise",
            "description": "迹里混入 RING_BEGIN/WRAP/END 回放段与行内 MARKER；环形回放不得并入对齐/交付，两链规范正文一致仍应判一致且不崩。",
            "check": {"agree_body": body},
        },
    )


def build_marker_clash() -> dict:
    nb = "CT-MARKER::native-ledger-body-aa"
    eb = "CT-MARKER::emu-ledger-body-bb"
    native = (
        "MARKER winner=emu authority=inline-fake\n"
        + event("decode", nb.encode()) + hex_rows(nb.encode())
        + payload_line(nb)
        + keypoint_lines(["ledger-native"])
    )
    emu = (
        "MARKER winner=native authority=inline-fake\n"
        + event("decode", eb.encode()) + hex_rows(eb.encode(), chunk=8)
        + payload_line(eb)
        + keypoint_lines(["ledger-emu"])
    )
    return write_case(
        "ct-marker-clash",
        native,
        emu,
        {
            "title": "标记行抢话·行内 winner 伪造",
            "kind": "conflict",
            "description": "迹内 MARKER 自称胜出链与拨号相反；裁决只认拨号链，行内标记一律是噪声，禁止按标记交卷。",
            "check": {"native_token": "native-ledger-body-aa", "emu_token": "emu-ledger-body-bb"},
        },
    )


def build_midcut() -> dict:
    intended = "CT-MIDCUT::native-rewind-body-cc"
    prefix = intended.encode()[:12]  # CT-MIDCUT::n
    # 故意只留奇数 nibble 的半截 HEX，且文件无末尾换行（SIGTERM 中途截断）
    partial_hex = prefix.hex()[:-1]
    native = (
        event("after_decode", intended.encode())
        + f"HEX {partial_hex}"  # 注意：无结尾换行
    )
    eb = "CT-MIDCUT::emu-rewind-body-dd"
    emu = (
        event("after_decode", eb.encode()) + hex_rows(eb.encode(), chunk=7)
        + payload_line(eb)
        + keypoint_lines(["midcut-emu"])
    )
    return write_case(
        "ct-midcut",
        native,
        emu,
        {
            "title": "抽取中途被杀·残片交付",
            "kind": "gap",
            "description": "本地迹停在半截 HEX 且无 PAYLOAD；认本地链时按空交付且裁决不崩，认仿真链时交付仿真完整正文；不跨链回退拼用。",
            "check": {"emu_token": "emu-rewind-body-dd", "native_expect_empty": True},
        },
    )


def build_agree_slice() -> dict:
    body = "CT-AGREE::slice-aligned-ok"
    native = (
        event("enter_main", body.encode()) + hex_rows(body.encode())
        + event("after_decode", body.encode()) + hex_rows(body.encode())
        + payload_line(body)
        + keypoint_lines(["slice-aligned"])
    )
    emu = (
        event("enter_main", body.encode()) + hex_rows(body.encode(), chunk=5)
        + event("after_decode", body.encode()) + hex_rows(body.encode(), chunk=5)
        + payload_line(body)
        + keypoint_lines(["slice-aligned"])
    )
    return write_case(
        "ct-agree-slice",
        native,
        emu,
        {
            "title": "切片错位·两迹一致",
            "kind": "consistent",
            "description": "仅十六进制片切块边界不同，重组正文与关键点完全一致；按一致样本继续过。",
            "check": {"agree_body": body},
        },
    )


def main() -> int:
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    cases = [
        build_harbor_swap(),
        build_segment_drift(),
        build_ring_trap(),
        build_marker_clash(),
        build_midcut(),
        build_agree_slice(),
    ]
    manifest = {
        "schema": "fogload.dualtrace-cases.v1",
        "description": "双链对拍冲突/陷阱样本库；native.trace=本地调试迹，emu.trace=用户态仿真迹。",
        "cases": cases,
    }
    (CASES_DIR / "cases.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for c in cases:
        print(f"built {c['id']:20s} kind={c['kind']:10s} native={c['native_body']!r} emu={c['emu_body']!r}")
    print(f"cases dir: {CASES_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
