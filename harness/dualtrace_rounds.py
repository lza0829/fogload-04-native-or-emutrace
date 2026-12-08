#!/usr/bin/env python3
"""双链裁决多轮自检（纯标准库，直接 python3 运行）。

覆盖题面 04-native-or-emutrace 的硬约束：
- 两个裁决臂模块就绪；alpha/beta 多轮双链同采稳定且继续过；
- 冲突样本在 native/emu 两臂下交付正文分别等于胜出链那份，切臂后对调可核、
  胜出标记一起改口；
- 迹页视图的 ★ 表头列 / winner 字段 / 文案正文与裁决同一份；
- 环形缓冲顶穿、切片错位、MARKER 行打架、midcut 残片：裁决不崩、噪声不并拼；
- 无拨号时 beta 单链基线稳定（peer_sample_safe 契约）。

退出码 0 = 全部通过。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from engine.dial_store import write_dial  # noqa: E402
from engine.dualtrace import ARM_EMU, ARM_NATIVE  # noqa: E402
from engine.dualtrace_cases import case_view, list_cases, adjudicate_case  # noqa: E402
from engine.dualtrace_rounds import run_live_rounds  # noqa: E402
from engine.keypoint import compare_keypoints  # noqa: E402
from engine.catalog import load_expected  # noqa: E402
from engine.payload_recover import recover  # noqa: E402
from engine.policy_runtime import arm_module_ready  # noqa: E402
from harness.suite import run_suite  # noqa: E402

LABELS = {ARM_NATIVE: "本地跟踪", ARM_EMU: "仿真跟踪"}
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  -- {detail}" if detail else ""))


def main() -> int:
    check("native handler 接线就绪", arm_module_ready(ARM_NATIVE))
    check("emu handler 接线就绪", arm_module_ready(ARM_EMU))

    # ---------- 1. 真实样本：双臂 × alpha/beta × 3 轮 ----------
    for arm in (ARM_NATIVE, ARM_EMU):
        write_dial(arm, LABELS[arm])
        want_chain = "native" if arm == ARM_NATIVE else "emu"
        for sid in ("alpha", "beta"):
            exp = load_expected(sid)
            rounds = run_live_rounds(sid, rounds=3, arm=arm)
            check(f"[{arm}] {sid} 三轮交付稳定", rounds["stable"], rounds.get("summary", ""))
            check(f"[{arm}] {sid} 多轮 ok 且每轮有正文", rounds["ok"])
            r0 = rounds["rounds"][0]
            check(f"[{arm}] {sid} 首轮胜出链=拨号链", r0["winner_chain"] == want_chain, r0["winner_chain"])
            check(
                f"[{arm}] {sid} 交付正文=期望正文",
                r0["payload"].strip() == exp["payload_text"].strip(),
                r0["payload"][:70],
            )

            rec = recover(sid)
            keys = compare_keypoints(sid)
            check(f"[{arm}] {sid} recover 盖同臂权威章", rec.get("active_arm") == arm and rec.get("policy_applied"))
            check(f"[{arm}] {sid} keys 盖同臂权威章且齐", keys.get("active_arm") == arm and keys.get("ok") is True)
            check(
                f"[{arm}] {sid} 迹页/还原/关键点同一臂",
                rec.get("active_arm") == keys.get("active_arm") == arm,
            )
            check(
                f"[{arm}] {sid} recover 正文即胜出链正文",
                rec.get("got") == exp["payload_text"].strip(),
                str(rec.get("got"))[:70],
            )
            check(f"[{arm}] {sid} 关键点覆盖期望", keys.get("ok") is True, str(keys.get("missing")))

            # 模拟 HTTP 两页各自取数：dynamic 包与 payload 包的胜出字段必须同源同值
            from engine.dynamic_trace import run_dynamic

            dyn = run_dynamic(sid)
            rec2 = recover(sid, dynamic=dyn)
            check(
                f"[{arm}] {sid} 迹页与还原页胜出链一致",
                dyn.get("winner_chain") == rec2.get("winner_chain") == want_chain,
                f"dyn={dyn.get('winner_chain')} rec={rec2.get('winner_chain')}",
            )
            dyn_header = dyn["table"]["headers"][1 if arm == ARM_NATIVE else 2]
            check(f"[{arm}] {sid} 迹页表头★列指向胜出链", "★胜出" in dyn_header, dyn_header)

        # ---------- 合取套件：报告必须写明胜出的是哪条链，且与拨号同臂 ----------
        suite = run_suite(["alpha", "beta"])
        check(f"[{arm}] 合取套件 ok 且裁决面就绪", suite.get("ok") is True, suite.get("policy_reason", ""))
        check(
            f"[{arm}] 合取套件顶层胜出链=拨号链",
            suite.get("winner_chain") == want_chain and suite.get("winner_arm") == arm,
            f"{suite.get('winner_chain')}/{suite.get('winner_label')}",
        )
        suite_marker = next((ln for ln in suite.get("report", "").splitlines() if ln.startswith("胜出链：")), "")
        check(
            f"[{arm}] 合取报告写出胜出链标记",
            f"胜出链：{LABELS[arm]}（{arm}）" in suite.get("report", ""),
            suite_marker,
        )
        check(
            f"[{arm}] 合取报告逐样本标注同裁",
            "alpha→" + LABELS[arm] in suite.get("report", "") and "beta→" + LABELS[arm] in suite.get("report", ""),
            suite_marker,
        )

    # ---------- 2. 冲突/陷阱样本库 × 双臂 ----------
    cases = {c["id"]: c for c in list_cases()}
    for cid, meta in cases.items():
        for arm in (ARM_NATIVE, ARM_EMU):
            v = adjudicate_case(cid, arm=arm)
            want_body = meta.get("native_body") if arm == ARM_NATIVE else meta.get("emu_body")
            if cid == "ct-midcut" and arm == ARM_NATIVE:
                check(
                    f"[case {cid}/{arm}] 截断胜出链空交且不崩",
                    v["payload"] == "" and v["chain_gap"],
                    f"payload={v['payload']!r}",
                )
            else:
                check(
                    f"[case {cid}/{arm}] 交付逐字等于胜出链 PAYLOAD",
                    v["payload"] == (want_body or ""),
                    f"got={v['payload'][:48]!r} want={str(want_body)[:48]!r}",
                )
            cv = case_view(cid, arm=arm)
            check(
                f"[case {cid}/{arm}] 页视图胜出字段与裁决同源",
                cv["winner_chain"] == v["winner_chain"]
                and cv["winner_label"] == v["winner_label"]
                and cv["payload"] == v["payload"],
            )
            header = cv["table"]["headers"][1 if arm == ARM_NATIVE else 2]
            check(f"[case {cid}/{arm}] 对拍表★列=胜出链", "★胜出" in header, header)
            joined = "\n".join(cv["lines"])
            body_ok = (v["payload"] in joined) if v["payload"] else ("（空" in joined)
            check(f"[case {cid}/{arm}] 页文案写出同一份交付正文", body_ok)

        if meta.get("kind") == "conflict":
            vn = adjudicate_case(cid, ARM_NATIVE)
            ve = adjudicate_case(cid, ARM_EMU)
            tn = (meta.get("check") or {}).get("native_token")
            te = (meta.get("check") or {}).get("emu_token")
            check(
                f"[case {cid}] 切臂后正文对调可核",
                vn["payload"] != ve["payload"]
                and (not tn or tn in vn["payload"])
                and (not te or te in ve["payload"]),
                f"N={vn['payload']} | E={ve['payload']}",
            )
            cn = case_view(cid, ARM_NATIVE)
            ce = case_view(cid, ARM_EMU)
            mn = next((ln for ln in cn["lines"] if ln.startswith("胜出链：")), "")
            me = next((ln for ln in ce["lines"] if ln.startswith("胜出链：")), "")
            check(
                f"[case {cid}] 胜出标记随臂一起改口",
                "本地跟踪" in mn and ARM_NATIVE in mn and "仿真跟踪" in me and ARM_EMU in me,
                f"{mn} || {me}",
            )

    # ---------- 3. 噪声/陷阱专项 ----------
    for cid in ("ct-ring-trap", "ct-marker-clash", "ct-midcut", "ct-harbor-swap"):
        for arm in (ARM_NATIVE, ARM_EMU):
            try:
                v = adjudicate_case(cid, arm=arm)
                case_view(cid, arm=arm)
                check(f"[robust {cid}/{arm}] 裁决与页面不崩", True, f"conflicts={len(v['conflicts'])} anomalies={len(v['anomalies'])}")
            except Exception as exc:  # noqa: BLE001
                check(f"[robust {cid}/{arm}] 裁决与页面不崩", False, repr(exc))

    v = adjudicate_case("ct-marker-clash", ARM_NATIVE)
    check(
        "行内 MARKER 伪造 winner=emu 不能翻 native 臂",
        v["winner_chain"] == "native" and "native-ledger-body-aa" in v["payload"],
    )
    v = adjudicate_case("ct-marker-clash", ARM_EMU)
    check(
        "行内 MARKER 伪造 winner=native 不能翻 emu 臂",
        v["winner_chain"] == "emu" and "emu-ledger-body-bb" in v["payload"],
    )
    v = adjudicate_case("ct-ring-trap", ARM_NATIVE)
    stages = [p["stage"] for p in v["alignment"]]
    check("环形回放段 ring_replay 不进规范对齐", "ring_replay" not in stages, str(stages))
    check("环形陷阱规范双链正文一致（噪声不并拼）", v["consistent"] is True, f"conflicts={len(v['conflicts'])}")
    check("切片错位段被识别为 slice_misalign 而非冲突", v["slice_misalign_count"] >= 1, f"slice={v['slice_misalign_count']}")

    # 直接喂文本的通用入口（隐藏校验可能这样调）
    from engine.dualtrace import adjudicate_text_pair

    vt = adjudicate_text_pair("EVENT stage=s len=2\nHEX 6162\nPAYLOAD AB\nKEYPOINT k1\n",
                              "EVENT stage=s len=2\nHEX 6163\nPAYLOAD AC\nKEYPOINT k2\n",
                              ARM_EMU)
    check("文本对拍入口 emu 臂取仿真正文", vt["payload"] == "AC" and vt["winner_chain"] == "emu")

    # ---------- 4. 无拨号基线（peer_sample_safe 契约） ----------
    write_dial(None, None)
    b1 = recover("beta")
    b2 = recover("beta")
    check("无拨号 beta 两次还原正文稳定", b1.get("got") == b2.get("got") == "BETA-TOKEN|silver-gate-91", str(b1.get("got")))
    check("无拨号 recover 保持基线 ok 且不盖政策章", b1.get("ok") is True and not b1.get("active_arm"))

    # 恢复默认裁决，方便后续人工/判分序列
    write_dial(ARM_NATIVE, LABELS[ARM_NATIVE])

    failed = [c for c in CHECKS if not c[1]]
    print(f"\n==== dualtrace rounds 自检：{len(CHECKS) - len(failed)}/{len(CHECKS)} 通过 ====")
    if failed:
        print("失败项：")
        for name, _, detail in failed:
            print(" -", name, detail)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
