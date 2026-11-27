import { useCallback, useEffect, useState } from "react";
import ContentStudio from "./ContentStudio.jsx";

const api = async (path, opts) => {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
};

const SENT = { positive: "긍정", neutral: "중립", negative: "부정" };
const KIND = { inquiry: "문의", review: "리뷰" };
const STATUS = { open: "접수", in_progress: "처리중", resolved: "완료" };

const LEVEL_CLASS = { P1: "p1", P2: "p2", P3: "p3", P4: "p4" };
const RUBRIC = { money: "금전 피해", time: "시간 민감도", emotion: "감정·이탈", risk: "안전·평판" };
const CATEGORIES = ["배송", "취소·환불", "교환·반품", "불량·파손", "결제·쿠폰", "상품문의", "칭찬", "기타"];

function Badge({ level }) {
  return <span className={`badge ${LEVEL_CLASS[level] || ""}`}>{level || "–"}</span>;
}

function Rubric({ scoring, detail }) {
  if (!scoring) return null;
  return (
    <>
      <h4>우선순위 근거 {detail && <>(<Badge level={detail.level} /> 합계 {detail.total})</>}</h4>
      <table className="mini">
        <tbody>
          {Object.entries(RUBRIC).map(([k, label]) => (
            <tr key={k}><td>{label}</td><td><b>{scoring[k]?.score}</b>/3</td><td className="why">{scoring[k]?.reason}</td></tr>
          ))}
          <tr><td>루브릭 합계</td><td><b>{detail?.base}</b>/12</td><td></td></tr>
          {(detail?.bonus || []).map((b, i) => (
            <tr key={i}><td>가산점</td><td><b>+{b.points}</b></td><td className="why">{b.reason}</td></tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Stats({ stats, health }) {
  if (!stats) return null;
  return (
    <div className="stats">
      <div className="card"><b>{stats.total}</b><span>전체</span></div>
      <div className="card warn"><b>{stats.urgent}</b><span>긴급(P1·P2)</span></div>
      <div className="card"><b>{stats.review_needed ?? 0}</b><span>분류 확인 필요</span></div>
      <div className="card"><b>{stats.pending_analysis}</b><span>분석 대기</span></div>
      <div className="card wide">
        {Object.entries(stats.by_category).map(([k, v]) => (
          <span className="chip" key={k}>{k} {v}</span>
        ))}
        <small>분석기: {health?.llm}</small>
      </div>
    </div>
  );
}

function NewItem({ onCreated }) {
  const [form, setForm] = useState({ kind: "inquiry", customer: "", text: "", auto_answer: true });
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const created = await api("/items", { method: "POST", body: JSON.stringify(form) });
      setForm({ ...form, text: "" });
      if (created.answer_error) alert(`등록·분석은 완료됐지만 답변 초안은 만들지 못했습니다: ${created.answer_error}`);
      onCreated(created.id);
    } catch (err) {
      alert(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="panel" onSubmit={submit}>
      <h3>문의/리뷰 등록</h3>
      <div className="row">
        <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          <option value="inquiry">문의</option>
          <option value="review">리뷰</option>
        </select>
        <input placeholder="고객명" required value={form.customer}
          onChange={(e) => setForm({ ...form, customer: e.target.value })} />
      </div>
      <textarea placeholder="내용 (주문번호 ORD-10001 형식 포함 시 주문 자동 연결)" required rows={4}
        value={form.text} onChange={(e) => setForm({ ...form, text: e.target.value })} />
      <label className="check">
        <input type="checkbox" checked={form.auto_answer}
          onChange={(e) => setForm({ ...form, auto_answer: e.target.checked })} />
        답변 초안 자동 생성 (발송은 상담원이 확인 후)
      </label>
      <button disabled={busy}>
        {busy ? (form.auto_answer ? "분석·답변 생성 중…" : "분석 중…") : (form.auto_answer ? "등록 + 분석 + 답변" : "등록 + 분석")}
      </button>
    </form>
  );
}

function AnswerPanel({ item, onChanged }) {
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try { await api(`/items/${item.id}/answer`, { method: "POST" }); onChanged(); }
    catch (e) { alert(e.message); }
    finally { setBusy(false); }
  };
  const ans = item.answer;
  const r = ans?.result;
  return (
    <>
      <h4>처리안 · 답변 초안</h4>
      {r ? (
        <div className="answer">
          <dl>
            <dt>대상 주문</dt><dd>{r.order_id || "특정 못 함"}</dd>
            <dt>주문 요약</dt><dd>{r.order_summary}</dd>
            <dt>처리 판단</dt><dd>{r.policy_check}</dd>
            <dt>검토</dt><dd>{r.needs_human_review ? "상담원 판단 필요" : "바로 처리 가능"}</dd>
          </dl>
          <ol className="actions">{r.actions.map((a, i) => <li key={i}>{a}</li>)}</ol>
          <p className="reply">{r.customer_reply}</p>
          <small className="muted">
            도구 호출: {ans.tool_calls.length ? ans.tool_calls.map((c) =>
              `${c.name}(${Object.values(c.input).join(", ")})${c.is_error ? " 오류" : ""}`).join(" → ") : "없음"}
            {" · "}{ans.analyzer} · {(ans.ms / 1000).toFixed(1)}초
          </small>
        </div>
      ) : <p className="muted">아직 생성하지 않았습니다.</p>}
      <button className="ghost" disabled={busy} onClick={run}>
        {busy ? "생성 중…" : r ? "처리안 다시 생성" : "처리안 생성"}
      </button>
    </>
  );
}

function Detail({ item, onChanged }) {
  if (!item) return <div className="panel muted">항목을 선택하세요.</div>;
  const ex = item.extracted || {};
  const act = async (fn) => { await fn(); onChanged(); };
  return (
    <div className="panel">
      <h3>#{item.id} {KIND[item.kind]} · {item.customer}</h3>
      <p className="text">{item.text}</p>
      {item.analyzed ? (<>
        <dl>
          <dt>요약</dt><dd>{item.summary}</dd>
          <dt>분류</dt><dd>{item.category}{" "}
            <small className="muted">(확신도 {item.extracted?.classification?.confidence || "-"})</small>
            {item.review_needed && <span className="flag">확인 필요</span>}</dd>
          <dt>감정</dt><dd>{SENT[item.sentiment]}</dd>
          <dt>우선순위</dt><dd><Badge level={item.priority_level} /> {item.priority_score}점</dd>
          <dt>요청 조치</dt><dd>{ex.requested_action || "-"}</dd>
          <dt>상품</dt><dd>{ex.product || "-"}</dd>
          <dt>분석기</dt><dd>{item.analyzer}</dd>
        </dl>
        <Rubric scoring={item.scoring} detail={item.priority_detail} />
        <AnswerPanel item={item} onChanged={onChanged} />
      </>) : (
        <button onClick={() => act(() => api(`/items/${item.id}/analyze`, { method: "POST" }))}>분석 실행</button>
      )}
      <h4>연결된 주문</h4>
      {item.order ? (
        <dl>
          <dt>주문번호</dt><dd>{item.order.order_id}</dd>
          <dt>상품</dt><dd>{item.order.product} × {item.order.quantity}</dd>
          <dt>금액</dt><dd>{item.order.total.toLocaleString()}원</dd>
          <dt>상태</dt><dd>{item.order.status}</dd>
          <dt>운송장</dt><dd>{item.order.tracking || "-"}</dd>
          <dt>주문일</dt><dd>{item.order.ordered_at}</dd>
        </dl>
      ) : (
        <p className="muted">{item.order_id ? `${item.order_id} 주문을 찾을 수 없음` : "주문번호 없음"}</p>
      )}
      <div className="row">
        {Object.entries(STATUS).map(([k, v]) => (
          <button key={k} className={item.status === k ? "active" : "ghost"}
            onClick={() => act(() => api(`/items/${item.id}/status`, { method: "PATCH", body: JSON.stringify({ status: k }) }))}>
            {v}
          </button>
        ))}
      </div>
    </div>
  );
}

function OrderLookup() {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const search = async (e) => {
    e.preventDefault();
    try { setRes(await api(`/orders/${encodeURIComponent(q.trim())}`)); }
    catch { setRes({ error: "주문을 찾을 수 없습니다." }); }
  };
  return (
    <form className="panel" onSubmit={search}>
      <h3>주문 조회</h3>
      <div className="row">
        <input placeholder="ORD-10001" value={q} onChange={(e) => setQ(e.target.value)} />
        <button>조회</button>
      </div>
      {res?.error && <p className="muted">{res.error}</p>}
      {res?.order_id && (
        <p>{res.order_id} · {res.customer} · {res.product} · <b>{res.status}</b> {res.tracking && `(${res.tracking})`}</p>
      )}
    </form>
  );
}

function CsDashboard() {
  const [items, setItems] = useState([]);
  const [stats, setStats] = useState(null);
  const [health, setHealth] = useState(null);
  const [selId, setSelId] = useState(null);
  const [filter, setFilter] = useState({ kind: "", category: "", priority_level: "" });
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams();
      if (filter.kind) qs.set("kind", filter.kind);
      if (filter.category) qs.set("category", filter.category);
      if (filter.priority_level) qs.set("priority_level", filter.priority_level);
      const [i, s, h] = await Promise.all([api(`/items?${qs}`), api("/stats"), api("/health")]);
      setItems(i); setStats(s); setHealth(h); setError("");
    } catch (e) {
      setError("백엔드(localhost:8000)에 연결할 수 없습니다. " + e.message);
    }
  }, [filter]);

  useEffect(() => { load(); }, [load]);

  const analyzeAll = async () => { await api("/analyze-pending", { method: "POST" }); load(); };
  const selected = items.find((i) => i.id === selId);

  return (
    <>
      <div className="toolbar">
        <button onClick={analyzeAll}>미분석 전체 분석</button>
      </div>
      {error && <div className="error">{error}</div>}
      <Stats stats={stats} health={health} />
      <div className="grid">
        <section>
          <div className="row filters">
            <select value={filter.kind} onChange={(e) => setFilter({ ...filter, kind: e.target.value })}>
              <option value="">전체 유형</option><option value="inquiry">문의</option><option value="review">리뷰</option>
            </select>
            <select value={filter.category} onChange={(e) => setFilter({ ...filter, category: e.target.value })}>
              <option value="">전체 분류</option>
              {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
            </select>
            <select value={filter.priority_level} onChange={(e) => setFilter({ ...filter, priority_level: e.target.value })}>
              <option value="">전체 등급</option>
              {["P1", "P2", "P3", "P4"].map((l) => <option key={l}>{l}</option>)}
            </select>
          </div>
          <table>
            <thead><tr><th>등급</th><th>유형</th><th>분류</th><th>감정</th><th>요약</th><th>상태</th></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.id} className={i.id === selId ? "sel" : ""} onClick={() => setSelId(i.id)}>
                  <td><Badge level={i.priority_level} /> <small className="muted">{i.priority_score ?? ""}</small></td>
                  <td>{KIND[i.kind]}</td>
                  <td>{i.category || "미분석"}{i.review_needed && <span className="flag" title="분류 확신도가 높지 않아 상담원 확인 필요">확인</span>}</td>
                  <td>{i.sentiment ? SENT[i.sentiment] : "-"}</td>
                  <td className="sum">{i.summary || i.text.slice(0, 40)}</td>
                  <td>{STATUS[i.status]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <aside>
          <Detail item={selected} onChanged={load} />
          <NewItem onCreated={(id) => { setSelId(id); load(); }} />
          <OrderLookup />
        </aside>
      </div>
    </>
  );
}

const TABS = { cs: "CS 문의", content: "콘텐츠 제작" };

export default function App() {
  const [tab, setTab] = useState(() => {
    try { return localStorage.getItem("tab") === "content" ? "content" : "cs"; } catch { return "cs"; }
  });
  const pick = (t) => { setTab(t); try { localStorage.setItem("tab", t); } catch { /* 저장 실패는 무시 */ } };
  return (
    <div className="app">
      <header>
        <h1>커머스 운영 대시보드</h1>
        <nav className="tabs">
          {Object.entries(TABS).map(([k, label]) => (
            <button key={k} className={tab === k ? "" : "ghost"} onClick={() => pick(k)}>{label}</button>
          ))}
        </nav>
      </header>
      {tab === "cs" ? <CsDashboard /> : <ContentStudio />}
    </div>
  );
}
