import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { NavLink, Route, Routes } from "react-router-dom";

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.summary || data.detail || res.statusText);
  return data;
}

const SampleCtx = createContext({ sampleId: "alpha", setSampleId: () => {} });

// ---- 裁决臂上下文：全局唯一拨号，页头芯片 / 切臂按钮 / 各页面取数都跟它走 ----
const DialCtx = createContext({ arm: null, label: "", ready: false, refresh: async () => {}, setArm: async () => {} });

const ARMS = [
  {
    arm: "trace_prefer_native",
    chain: "native",
    label: "本地跟踪",
    chainName: "本地调试迹为准",
    cls: "arm-native",
  },
  {
    arm: "trace_prefer_emu",
    chain: "emu",
    label: "仿真跟踪",
    chainName: "用户态仿真迹为准",
    cls: "arm-emu",
  },
];

function armMeta(arm) {
  return ARMS.find((a) => a.arm === arm) || null;
}

function DialProvider({ children }) {
  const [dial, setDial] = useState({ arm: null, label: "", ready: false });
  const refresh = useCallback(async () => {
    try {
      const d = await api("/api/dial");
      setDial({ arm: d.arm || null, label: d.label || "", ready: d.ok === true });
    } catch {
      setDial({ arm: null, label: "", ready: false });
    }
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);
  const setArm = useCallback(
    async (arm) => {
      await api("/api/dial", { method: "POST", body: JSON.stringify({ arm }) });
      await refresh();
    },
    [refresh]
  );
  const value = useMemo(() => ({ ...dial, refresh, setArm }), [dial, refresh, setArm]);
  return <DialCtx.Provider value={value}>{children}</DialCtx.Provider>;
}

const useDial = () => useContext(DialCtx);

const NAV = [
  ["/", "样本目录"],
  ["/static", "静态扫读"],
  ["/dynamic", "动态调试迹"],
  ["/dualtrace", "双链对拍"],
  ["/payload", "荷载还原"],
  ["/keypoints", "关键点对读"],
  ["/memslice", "内存切片"],
  ["/suite", "抽取合取"],
  ["/dial", "裁决选择"],
  ["/contrast", "失败对照"],
];

// ---- 权威胜出横幅：迹页 / 还原页 / 对拍页共用同一组标量，禁止各页自判 ----
function WinnerBanner({ data }) {
  if (!data?.winner_chain) return null;
  const meta = armMeta(data.winner_arm || (data.winner_chain === "emu" ? ARMS[1].arm : ARMS[0].arm));
  const tone = data.chain_gap ? "gap" : data.has_conflict ? "conflict" : "consistent";
  const toneText = data.chain_gap
    ? "残片/缺口 · 胜出链空交也不回退拼用"
    : data.has_conflict
      ? "双迹冲突 · winner-only 交付"
      : "双链一致 · 原流程保持";
  return (
    <div className={`winner-banner tone-${tone} ${meta?.cls || ""}`} data-winner={data.winner_chain}>
      <div className="wb-star" aria-hidden>
        ★
      </div>
      <div className="wb-main">
        <div className="wb-title">
          胜出链：{data.winner_label || meta?.label || data.winner_chain}
          <code>{data.winner_arm || data.winner_chain}</code>
        </div>
        <div className="wb-sub">
          动态调试迹页的 ★ 高亮列与荷载还原交付正文，来自同一份双链裁决；切臂后两者一起改口。
        </div>
      </div>
      <div className="wb-tags">
        <span className={`tag tag-${tone}`}>{toneText}</span>
        {data.consistent === true && <span className="tag tag-ok">正文一致</span>}
      </div>
    </div>
  );
}

// ---- 表格：识别 4 列对齐表后，给胜出链列加 ★ 高亮，给冲突/错位行加状态色 ----
function DataTable({ table, winnerChain }) {
  if (!table?.headers) return null;
  const headers = table.headers;
  const isAlign = headers[0] === "阶段/对齐";
  const starCol = isAlign ? headers.findIndex((h) => h.includes("★胜出")) : -1;
  const winCol = isAlign ? (starCol >= 0 ? starCol : winnerChain === "emu" ? 2 : 1) : -1;
  const tableCls = winCol >= 0 ? `dual-table win-${winnerChain === "emu" ? "emu" : "native"}` : "";
  return (
    <table className={tableCls}>
      <thead>
        <tr>
          {headers.map((h, i) => (
            <th key={`h-${i}`} className={i === winCol ? "win-col" : ""}>
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {(table.rows || []).map((row, i) => {
          const verdictCell = isAlign ? String(row[3] || "") : "";
          const rowCls = verdictCell.includes("字节冲突")
            ? "row-conflict"
            : verdictCell.includes("切片错位")
              ? "row-slice"
              : verdictCell.includes("不可读")
                ? "row-gap"
                : "";
          return (
            <tr key={`r-${i}`} className={rowCls}>
              {row.map((cell, j) => (
                <td key={`c-${i}-${j}`} className={j === winCol ? "win-col" : ""}>
                  {cell}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Board({ title, data, err, busy, onRefresh, extra, footer }) {
  return (
    <section className="board">
      <div className="toolbar">
        {onRefresh && (
          <button type="button" disabled={busy} onClick={onRefresh}>
            {busy ? "处理中…" : "刷新"}
          </button>
        )}
        {extra}
      </div>
      {err && <p className="err">{err}</p>}
      <div className="badge-row">
        {data?.ok === true && <span className="badge ok">通过</span>}
        {data?.ok === false && <span className="badge bad">未通过</span>}
        {data?.static_failed === true && <span className="badge ok">静态失败面成立</span>}
        {data?.stable === true && <span className="badge ok">多轮稳定</span>}
        {data?.stable === false && <span className="badge bad">多轮漂移</span>}
      </div>
      <h2 className="board-title">{data?.title || title}</h2>
      <p className="summary">{data?.summary || (busy ? "读取中…" : "暂无数据")}</p>
      <WinnerBanner data={data} />
      {!!data?.lines?.length && (
        <ul className="lines">
          {data.lines.map((line, i) => (
            <li key={i} className={line.startsWith("交付正文") ? "line-delivery" : ""}>
              {line}
            </li>
          ))}
        </ul>
      )}
      {data?.report && <div className="report">{data.report}</div>}
      <DataTable table={data?.table} winnerChain={data?.winner_chain} />
      {footer}
    </section>
  );
}

function useUi(path, deps = []) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const load = useCallback(async () => {
    const id = ++seq.current;
    setBusy(true);
    setErr("");
    try {
      const d = await api(path);
      if (id === seq.current) setData(d);
    } catch (e) {
      if (id === seq.current) setErr(String(e.message || e));
    } finally {
      if (id === seq.current) setBusy(false);
    }
  }, [path]);
  useEffect(() => {
    load();
  }, [load, ...deps]);
  return { data, err, busy, load };
}

// ---- 裁决臂切换按钮组：写全局拨号，DialCtx 刷新后所有页面一起重取 ----
function ArmSwitch({ compact = false }) {
  const { arm, setArm } = useDial();
  const [pending, setPending] = useState("");
  async function choose(next) {
    setPending(next || "clear");
    try {
      await setArm(next);
    } catch (e) {
      window.alert(`切换裁决臂失败：${e.message || e}`);
    } finally {
      setPending("");
    }
  }
  return (
    <div className={`arm-switch ${compact ? "compact" : ""}`} role="group" aria-label="裁决臂切换">
      {ARMS.map((a) => (
        <button
          key={a.arm}
          type="button"
          disabled={!!pending}
          className={arm === a.arm ? `active ${a.cls}` : a.cls}
          onClick={() => choose(a.arm)}
        >
          <span className="as-label">
            {arm === a.arm ? "★ " : ""}
            {a.label}
          </span>
          {!compact && <small>{a.chainName}</small>}
        </button>
      ))}
      <button
        type="button"
        disabled={!!pending}
        className={!arm ? "active arm-clear" : "arm-clear"}
        onClick={() => choose(null)}
      >
        <span className="as-label">清空拨号</span>
        {!compact && <small>回到无政策基线</small>}
      </button>
      {pending && <span className="arm-pending">切换中…</span>}
    </div>
  );
}

function AuthorityChip() {
  const { arm, label } = useDial();
  const meta = armMeta(arm);
  return (
    <NavLink to="/dualtrace" className={`dial-chip ${meta?.cls || "arm-clear"}`} title="进入双链对拍页切换裁决臂">
      <span className="chip-dot" />
      <span className="chip-text">裁决臂：{label || "未选定（默认本地跟踪）"}</span>
      {meta && <b className="chip-star">★ {meta.label}</b>}
    </NavLink>
  );
}

function SamplesPage() {
  const { data, err, busy, load } = useUi("/api/samples");
  return (
    <Board
      title="样本目录"
      data={data}
      err={err}
      busy={busy}
      onRefresh={load}
      extra={
        <button
          type="button"
          onClick={async () => {
            await api("/api/rebuild", { method: "POST", body: "{}" });
            load();
          }}
        >
          重新编译样本
        </button>
      }
    />
  );
}

// 样本页（静态/迹/还原/关键点/切片/对照）：拨号臂变化时重新取数，保证各页权威同步
function SamplePage({ endpoint, title }) {
  const { sampleId } = useContext(SampleCtx);
  const { arm } = useDial();
  const { data, err, busy, load } = useUi(`${endpoint}?sample_id=${sampleId}`, [sampleId, arm]);
  return <Board title={title} data={data} err={err} busy={busy} onRefresh={load} />;
}

function DialPage() {
  const { data, err, busy, load } = useUi("/api/dial");
  const { refresh } = useDial();
  const rows = data?.table?.rows || [];
  async function pick(arm) {
    await api("/api/dial", { method: "POST", body: JSON.stringify({ arm }) });
    await Promise.all([load(), refresh()]);
  }
  return (
    <Board
      title="裁决选择"
      data={data}
      err={err}
      busy={busy}
      onRefresh={load}
      extra={
        <>
          {rows.map(([armId, label]) => (
            <button key={armId} type="button" disabled={busy} onClick={() => pick(armId)}>
              选用 {label || armId}
            </button>
          ))}
          <button type="button" disabled={busy} onClick={() => pick(null)}>
            清空
          </button>
        </>
      }
    />
  );
}

function SuitePage() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true);
    setErr("");
    try {
      const d = await api("/api/suite", { method: "POST", body: "{}" });
      setData(d);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Board
      title="抽取合取"
      data={data}
      err={err}
      busy={busy}
      onRefresh={run}
      extra={
        <button type="button" disabled={busy} onClick={run}>
          跑合取
        </button>
      }
    />
  );
}

// ---- 双链对拍页：真实样本多轮 + 冲突样本库 + 单例裁决明细 ----
function CaseLibrary({ selectedId, onOpen }) {
  const { arm } = useDial();
  const { data, err, busy, load } = useUi("/api/dualtrace/cases", [arm]);
  const rows = data?.table?.rows || [];
  return (
    <section className="board">
      <div className="toolbar">
        <button type="button" disabled={busy} onClick={load}>
          {busy ? "读取中…" : "刷新样本库"}
        </button>
        <span className="toolbar-note">列表裁决口径跟随顶部拨号；切臂后本表「当前胜出交付」整列改口</span>
      </div>
      {err && <p className="err">{err}</p>}
      <h2 className="board-title">{data?.title || "冲突/陷阱样本库"}</h2>
      <p className="summary">{data?.summary || "读取中…"}</p>
      <DataTable table={data?.table} winnerChain={armMeta(arm)?.chain} />
      <div className="case-actions">
        {rows.map((row) => {
          const id = row[0];
          return (
            <button
              key={id}
              type="button"
              className={`case-btn ${selectedId === id ? "active" : ""}`}
              onClick={() => onOpen(id)}
            >
              对拍 {id}
              <small>{row[1]}</small>
            </button>
          );
        })}
      </div>
    </section>
  );
}

function CaseDetail({ caseId }) {
  const { arm } = useDial();
  const { data, err, busy, load } = useUi(`/api/dualtrace/case/${encodeURIComponent(caseId)}`, [caseId, arm]);
  const winnerChain = data?.winner_chain || armMeta(arm)?.chain;
  return (
    <Board
      title={`冲突对拍 · ${caseId}`}
      data={data}
      err={err}
      busy={busy}
      onRefresh={load}
      extra={<ArmSwitch compact />}
      footer={
        data ? (
          <div className="case-footer">
            <div className={`body-box ${winnerChain === "emu" ? "win-emu" : "win-native"}`}>
              <div className="body-box-label">
                ★ 胜出链交付正文 —— 与「动态调试迹」页高亮列、「荷载还原」页正文同一份裁决（{data.winner_label}）
              </div>
              <div className="body-box-text">{data.payload || "（空——胜出链未还原出正文；不回退拼用对照链）"}</div>
            </div>
            <div className="swap-check">
              <b>切臂对调核验：</b>
              点上方「本地跟踪 / 仿真跟踪」后重取本用例，必须同时看到 —— ① 横幅「胜出链」改口；②
              对拍表 ★ 高亮列换到另一链；③ 正文盒换成另一份逐字正文。三者缺一即裁决口径被污染。
            </div>
          </div>
        ) : null
      }
    />
  );
}

function DualTracePage() {
  const { sampleId } = useContext(SampleCtx);
  const { arm } = useDial();
  const [rounds, setRounds] = useState(3);
  const [selectedCase, setSelectedCase] = useState("ct-harbor-swap");
  const roundsUi = useUi(
    `/api/dualtrace?sample_id=${encodeURIComponent(sampleId)}&rounds=${rounds}`,
    [sampleId, rounds, arm]
  );
  return (
    <div className="dual-page">
      <section className="board dual-hero">
        <div className="dual-hero-head">
          <div className="dual-hero-text">
            <h2 className="board-title">双链同时采集 · 对拍裁决</h2>
            <p className="summary">
              本地调试迹（真实二进制运行）与用户态仿真迹（ELF 符号表驱动的独立解码模拟）同轮各吐一份
              EVENT/HEX/PAYLOAD/KEYPOINT 迹；十六进制切片粒度允许不同，按重组字节对拍。冲突时按裁决臂
              winner-only 只交一条链，另一条仅作对照；环形缓冲顶穿、切片边界、行内 MARKER 打架一律登记不并拼。
            </p>
          </div>
          <ArmSwitch />
        </div>
        <div className="dual-flow" aria-hidden>
          <span>① 双链同采</span>
          <i>→</i>
          <span>② 段对齐 / 噪声隔离</span>
          <i>→</i>
          <span>③ 拨号 winner-only 裁决</span>
          <i>→</i>
          <span>④ 迹页 ★列 = 还原正文</span>
        </div>
      </section>

      <Board
        title="真实样本多轮对拍"
        data={roundsUi.data}
        err={roundsUi.err}
        busy={roundsUi.busy}
        onRefresh={roundsUi.load}
        extra={
          <div className="rounds-ctrl">
            <span className="toolbar-note">轮次</span>
            {[3, 5, 8].map((n) => (
              <button
                key={n}
                type="button"
                className={rounds === n ? "seg-active" : ""}
                onClick={() => setRounds(n)}
              >
                {n} 轮
              </button>
            ))}
          </div>
        }
      />

      <CaseLibrary selectedId={selectedCase} onOpen={setSelectedCase} />
      <CaseDetail key={selectedCase} caseId={selectedCase} />
    </div>
  );
}

function Shell({ children }) {
  const { sampleId, setSampleId } = useContext(SampleCtx);
  return (
    <div className="lab">
      <aside className="rail">
        <div className="mark">
          雾载
          <small>静态看不到的正文，放到动态迹里抠出来。还原要对，关键点要对，纯静态必须失败。</small>
        </div>
        <nav>
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => (isActive ? "active" : "")}>
              {label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <main className="work">
        <div className="topbar">
          <div>
            <h1>动态取证工作台</h1>
            <p>页面只展示摘要、条目和表格，不展示原始结构包；双链裁决口径全局唯一。</p>
          </div>
          <div className="topbar-right">
            <AuthorityChip />
            <div className="sample-pick">
              <label htmlFor="sid">当前样本</label>
              <select id="sid" value={sampleId} onChange={(e) => setSampleId(e.target.value)}>
                <option value="alpha">晨雾样本 alpha</option>
                <option value="beta">夜雾样本 beta</option>
              </select>
            </div>
          </div>
        </div>
        {children}
      </main>
    </div>
  );
}

export default function App() {
  const [sampleId, setSampleId] = useState("alpha");
  return (
    <DialProvider>
      <SampleCtx.Provider value={{ sampleId, setSampleId }}>
        <Shell>
          <Routes>
            <Route path="/" element={<SamplesPage />} />
            <Route path="/static" element={<SamplePage endpoint="/api/static" title="静态扫读" />} />
            <Route path="/dynamic" element={<SamplePage endpoint="/api/dynamic" title="动态调试迹" />} />
            <Route path="/dualtrace" element={<DualTracePage />} />
            <Route path="/payload" element={<SamplePage endpoint="/api/payload" title="荷载还原" />} />
            <Route path="/keypoints" element={<SamplePage endpoint="/api/keypoints" title="关键点对读" />} />
            <Route path="/memslice" element={<SamplePage endpoint="/api/memslice" title="内存切片" />} />
            <Route path="/suite" element={<SuitePage />} />
            <Route path="/dial" element={<DialPage />} />
            <Route path="/contrast" element={<SamplePage endpoint="/api/contrast" title="失败对照" />} />
          </Routes>
        </Shell>
      </SampleCtx.Provider>
    </DialProvider>
  );
}
