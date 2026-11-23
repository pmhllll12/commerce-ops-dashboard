import { useCallback, useEffect, useState } from "react";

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

function scoreClass(s) {
  if (s == null) return "";
  return s >= 70 ? "hi" : s >= 45 ? "mid" : "lo";
}

function Stats({ stats, health }) {
  if (!stats) return null;
  return (
    <div className="stats">
      <div className="card"><b>{stats.total}</b><span>전체</span></div>
      <div className="card warn"><b>{stats.urgent}</b><span>긴급(70+)</span></div>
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
  const [form, setForm] = useState({ kind: "inquiry", customer: "", text: "" });
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api("/items", { method: "POST", body: JSON.stringify(form) });
      setForm({ ...form, text: "" });
      onCreated();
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
      <button disabled={busy}>{busy ? "분석 중…" : "등록 + 분석"}</button>
    </form>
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
      {item.analyzed ? (
        <dl>
          <dt>요약</dt><dd>{item.summary}</dd>
          <dt>분류</dt><dd>{item.category}</dd>
          <dt>감정</dt><dd>{SENT[item.sentiment]}</dd>
          <dt>긴급도</dt><dd>{item.urgency}/5 (우선순위 {item.priority_score})</dd>
          <dt>요청 조치</dt><dd>{ex.requested_action || "-"}</dd>
          <dt>상품</dt><dd>{ex.product || "-"}</dd>
          <dt>분석기</dt><dd>{item.analyzer}</dd>
        </dl>
      ) : (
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

export default function App() {
  const [items, setItems] = useState([]);
  const [stats, setStats] = useState(null);
  const [health, setHealth] = useState(null);
  const [selId, setSelId] = useState(null);
  const [filter, setFilter] = useState({ kind: "", category: "" });
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams();
      if (filter.kind) qs.set("kind", filter.kind);
      if (filter.category) qs.set("category", filter.category);
      const [i, s, h] = await Promise.all([api(`/items?${qs}`), api("/stats"), api("/health")]);
      setItems(i); setStats(s); setHealth(h); setError("");
    } catch (e) {
      setError("백엔드(localhost:8000)에 연결할 수 없습니다. " + e.message);
    }
  }, [filter]);

  useEffect(() => { load(); }, [load]);

  const analyzeAll = async () => { await api("/analyze-pending", { method: "POST" }); load(); };
  const selected = items.find((i) => i.id === selId);
  const categories = Object.keys(stats?.by_category || {});

  return (
    <div className="app">
      <header>
        <h1>커머스 운영 대시보드</h1>
        <button onClick={analyzeAll}>미분석 전체 분석</button>
      </header>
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
              {categories.map((c) => <option key={c}>{c}</option>)}
            </select>
          </div>
          <table>
            <thead><tr><th>점수</th><th>유형</th><th>분류</th><th>감정</th><th>요약</th><th>상태</th></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.id} className={i.id === selId ? "sel" : ""} onClick={() => setSelId(i.id)}>
                  <td><span className={`score ${scoreClass(i.priority_score)}`}>{i.priority_score ?? "–"}</span></td>
                  <td>{KIND[i.kind]}</td>
                  <td>{i.category || "미분석"}</td>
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
          <NewItem onCreated={load} />
          <OrderLookup />
        </aside>
      </div>
    </div>
  );
}
