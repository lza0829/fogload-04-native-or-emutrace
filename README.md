# 雾载（fogload）

动态二进制取证观测仓：静态扫读失败面 + 动态调试迹 + 荷载还原 + 关键点合取。

## 端口

- 观测页 http://127.0.0.1:9600
- 控制面 http://127.0.0.1:14600

## 起栈

```bash
cd claude-workspace/fogload/source
docker compose down -v
docker compose up -d --build
```

## 0-1

1. 样本目录能看到晨雾 / 夜雾
2. 静态扫读：明文未出现（失败面成立）
3. 动态调试迹 / 荷载还原 / 关键点对读通过
4. 抽取合取总评通过；页面无原始结构包

## 双链裁决（nn=04 native-or-emutrace）

同一轮采集两条迹，行协议同为 `EVENT/HEX/PAYLOAD/KEYPOINT`：

- **本地调试迹（native）**：真实样本二进制运行吐出（`data/runs/<sid>-<run>.trace`）。
- **用户态仿真迹（emu）**：`engine/emu_trace.py` 按 ELF `.symtab` 中的编码数组与解码计划独立模拟，切片粒度可不同，产物 `<sid>-<run>.emu.trace`。

裁决铁律（`engine/dualtrace.py`）：

- 段对齐按阶段名配对、顺序兜底；重组字节一致但切块不同记 `slice_misalign`，不判冲突；真分歧记 `conflict`。
- `RING_BEGIN/END` 环形回放区与行内 `MARKER/RING_*` 只登记异常/标记，**不进对齐、不并拼交付**；重复 PAYLOAD、奇长度 hex、截断残片全部容错不崩。
- 冲突时 winner-only：拨号 `trace_prefer_native`（本地跟踪，默认）只交 native，emu 仅对照；拨号 `trace_prefer_emu`（仿真跟踪）只交 emu，native 冲突段整段作废。两份字节/正文永不合并。
- `engine/authority.py` 是唯一权威内核：动态迹、荷载还原、关键点、内存切片、失败对照与合取套件都经 `stamp_current/apply_policy_for` 盖同一裁决章；页面 ★ 高亮列、胜出横幅、`payload` 正文同源于 verdict，杜绝「页上高亮本地、还原按仿真交卷」。
- 拨号存 `data/dial.json`，`GET/POST /api/dial` 切换；前端顶栏芯片与 `/dualtrace` 页切臂按钮写同一拨号，切臂后所有页面随 `arm` 重新取数，正文与胜出标记一起改口。

固定考场 `fixtures/dualtrace/cases/`（由 `harness/build_dualtrace_cases.py` 生成）：`ct-harbor-swap` / `ct-segment-drift` 两份可对调正文冲突，`ct-ring-trap` 环形顶穿+伪造 MARKER，`ct-marker-clash` 行内 MARKER 互冒，`ct-midcut` 截断残片（native 臂空交不崩），`ct-agree-slice` 仅切片错位。

页面与接口：

- 前端导航「双链对拍」(`/dualtrace`)：真实 alpha/beta 多轮对拍（`GET /api/dualtrace?sample_id=&rounds=`）、样本库（`GET /api/dualtrace/cases`）、单例裁决明细（`GET /api/dualtrace/case/<id>?arm=`），含胜出横幅、★列高亮、交付正文盒与切臂核验提示。
- 既有 `/dynamic`、`/payload` 等页在拨号切换后同步改口；alpha/beta 双臂下正文与关键点始终一致，单链一致基线与静态失败面保持不变。

验证（纯标准库，系统 python3 即可）：

```bash
python3 -I harness/dualtrace_rounds.py          # 124 项矩阵：双臂×alpha/beta×3轮 + 合取胜出链 + 6 用例×双臂 + 噪声陷阱
for f in fixtures/dualtrace/*.py; do python3 -I "$f"; done   # 7 个验收脚本，全部 rc=0
cd frontend && npm run build                     # 前端构建
```

起控制面（需 fastapi/uvicorn，见 `backend/requirements.txt`）：

```bash
PYTHONPATH=/workspace FOGLOAD_SAMPLES=/workspace/samples FOGLOAD_RUNS=/workspace/data/runs \
  python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 14600
cd frontend && npm run dev   # 5173，/api 代理到 14600；或 docker compose up -d --build 后访问 http://127.0.0.1:9600
```

