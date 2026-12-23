import { useCallback, useEffect, useRef, useState } from "react";
import Login from "./Login.jsx";
import EvalResults from "./EvalResults.jsx";

// 로그인이 풀리면(401) 화면 전체를 로그인 화면으로 돌린다.
const AUTH_LOST = "auth-lost";
const api = async (path, opts) => {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (res.status === 401) {
    window.dispatchEvent(new Event(AUTH_LOST));
    throw new Error("로그인이 필요합니다.");
  }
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

// 지금 답하는 쪽을 그대로 보여 준다 (API 크레딧 부족 등으로 Claude를 못 쓰면 규칙 기반)
const analyzerName = (a) => (a?.startsWith("rules") ? "규칙 기반" : a);
const analyzerNow = (h) => (!h ? "-" : h.llm_active === false ? "규칙 기반으로 동작 중 (Claude 연결 안 됨)" : h.llm);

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
        <small>분석기: {analyzerNow(health)}</small>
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
    try {
      const res = await api(`/items/${item.id}/answer`, { method: "POST" });
      if (res.answer_kept) alert("지금은 Claude를 쓸 수 없어 저장된 Claude 처리안을 그대로 두었습니다.");
      onChanged();
    }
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
            <dt>근거 조항</dt>
            <dd>
              {ans.policy_clauses?.length ? (
                <ul className="clauses">
                  {ans.policy_clauses.map((c) => (
                    <li key={c.clause_id}><b>{c.ref} ({c.title})</b> {c.body}</li>
                  ))}
                </ul>
              ) : "없음"}
            </dd>
            <dt>검토</dt><dd>{r.needs_human_review ? "상담원 판단 필요" : "바로 처리 가능"}</dd>
          </dl>
          {ans.warnings?.length > 0 && (
            <ul className="warnings">{ans.warnings.map((w, i) => <li key={i}>⚠ {w}</li>)}</ul>
          )}
          <ol className="actions">{r.actions.map((a, i) => <li key={i}>{a}</li>)}</ol>
          <p className="reply">{r.customer_reply}</p>
          <small className="muted">
            도구 호출: {ans.tool_calls.length ? ans.tool_calls.map((c) =>
              `${c.name}(${Object.values(c.input).join(", ")})${c.is_error ? " 오류" : ""}`).join(" → ") : "없음"}
            {" · "}{analyzerName(ans.analyzer)} · {(ans.ms / 1000).toFixed(1)}초
            {ans.pregenerated && ` · 미리 생성한 결과 (${ans.generated_at})`}
          </small>
        </div>
      ) : <p className="muted">아직 생성하지 않았습니다.</p>}
      <button className="ghost" disabled={busy} onClick={run}>
        {busy ? "생성 중…" : r ? "처리안 다시 생성" : "처리안 생성"}
      </button>
    </>
  );
}

function Detail({ item, onChanged, onBack }) {
  if (!item) return <div className="panel muted">항목을 선택하세요.</div>;
  const ex = item.extracted || {};
  const act = async (fn) => { await fn(); onChanged(); };
  return (
    <div className="panel detail">
      {onBack && <button className="ghost back" onClick={onBack}>← 목록으로</button>}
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
          <dt>분석기</dt><dd>{analyzerName(item.analyzer)}</dd>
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

function OrderLookup({ initial = "" }) {
  const [q, setQ] = useState(initial);
  const [res, setRes] = useState(null);
  const lookup = async (id) => {
    try { setRes(await api(`/orders/${encodeURIComponent(id.trim())}`)); }
    catch { setRes({ error: "주문을 찾을 수 없습니다." }); }
  };
  const search = (e) => { e.preventDefault(); lookup(q); };
  useEffect(() => { if (initial) { setQ(initial); lookup(initial); } }, [initial]);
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

function ItemTable({ items, selId, onSelect }) {
  if (!items.length) return <p className="muted empty">조건에 맞는 문의·리뷰가 없습니다.</p>;
  return (
    <table>
      <thead><tr><th>등급</th><th>유형</th><th>분류</th><th>감정</th><th>고객</th><th>요약</th><th>상태</th></tr></thead>
      <tbody>
        {items.map((i) => (
          <tr key={i.id} className={i.id === selId ? "sel" : ""} onClick={() => onSelect(i.id)}>
            <td><Badge level={i.priority_level} /> <small className="muted">{i.priority_score ?? ""}</small></td>
            <td>{KIND[i.kind]}</td>
            <td>{i.category || "미분석"}{i.review_needed && <span className="flag" title="분류 확신도가 높지 않아 상담원 확인 필요">확인</span>}</td>
            <td>{i.sentiment ? SENT[i.sentiment] : "-"}</td>
            <td>{i.customer}</td>
            <td className="sum">{i.summary || i.text.slice(0, 40)}</td>
            <td>{STATUS[i.status]}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function OrderList({ onPick }) {
  const [orders, setOrders] = useState(null);
  useEffect(() => { api("/orders").then(setOrders).catch(() => setOrders([])); }, []);
  if (!orders) return <p className="muted">불러오는 중…</p>;
  return (
    <table>
      <thead><tr><th>주문번호</th><th>고객</th><th>상품</th><th>금액</th><th>상태</th><th>주문일</th></tr></thead>
      <tbody>
        {orders.map((o) => (
          <tr key={o.order_id} onClick={() => onPick(o.order_id)}>
            <td>{o.order_id}</td><td>{o.customer}</td><td className="sum">{o.product} × {o.quantity}</td>
            <td>{o.total.toLocaleString()}원</td><td>{o.status}</td><td>{o.ordered_at}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const TOOL_KO = {
  get_order: "주문 조회", find_orders_by_customer: "고객 주문 찾기", search_policy: "정책 검색",
  list_items: "문의 목록", get_item: "문의 상세", get_stats: "통계", create_answer_draft: "처리안 생성", web_search: "웹 검색", web_extract: "웹페이지 읽기",
};

function AgentChat({ selected, onChanged }) {
  const [msgs, setMsgs] = useState([
    { role: "assistant", content: "안녕하세요! 주문 조회, 이용정책 확인, 문의 현황, 처리안 작성을 도와드립니다.", intro: true },
  ]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const logRef = useRef(null);

  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" }); }, [msgs, busy]);

  const send = async (content) => {
    content = content.trim();
    if (!content || busy) return;
    const next = [...msgs, { role: "user", content }];
    setMsgs(next); setText(""); setBusy(true);
    try {
      const history = next.filter((m) => !m.intro && !m.error).map(({ role, content }) => ({ role, content }));
      const res = await api("/agent/chat", {
        method: "POST", body: JSON.stringify({ messages: history, item_id: selected?.id ?? null }),
      });
      setMsgs((m) => [...m, { role: "assistant", content: res.reply, tools: res.tool_calls, analyzer: res.analyzer, toolSource: res.tool_source, ms: res.ms }]);
      if (res.changed_item_ids?.length) onChanged();
    } catch (e) {
      setMsgs((m) => [...m, { role: "assistant", content: `답을 받지 못했습니다. ${e.message}`, error: true }]);
    } finally {
      setBusy(false);
    }
  };

  const chips = selected
    ? [`#${selected.id} 처리안 만들어줘`, "이 문의 주문 상태 알려줘", "이 문의에 맞는 정책 조항은?"]
    : ["긴급 문의 알려줘", "ORD-10001 배송 어디쯤이야?", "단순변심 반품 기간은?"];

  return (
    <aside className="chat" aria-label="Agent 채팅">
      <div className="chat-head">
        <span className="ai">AI</span><b>Agent 채팅</b>
        <button className="ghost clear" disabled={busy || msgs.length < 2}
          onClick={() => setMsgs((m) => m.slice(0, 1))}>새 대화</button>
      </div>
      <div className="chat-log" ref={logRef} aria-live="polite">
        {msgs.map((m, i) => (
          <div key={i} className={`msg ${m.role === "user" ? "me" : "bot"} ${m.error ? "err" : ""}`}>
            {m.content}
            {m.tools?.length > 0 && (
              <div className="tools">{m.tools.map((t) => `${TOOL_KO[t.name] || t.name}${t.is_error ? "(실패)" : ""}`).join(" → ")}</div>
            )}
            {m.analyzer && <div className="meta">{analyzerName(m.analyzer)}{m.toolSource ? ` · 도구: ${m.toolSource}` : ""} · {(m.ms / 1000).toFixed(1)}초</div>}
          </div>
        ))}
        {busy && <div className="msg bot typing"><span /><span /><span /></div>}
      </div>
      <div className="chips">
        {chips.map((c) => <button key={c} className="ghost chip-btn" disabled={busy} onClick={() => send(c)}>{c}</button>)}
      </div>
      {selected && (
        <div className="chat-context">보고 있는 문의: <b>#{selected.id}</b> {selected.customer} · {selected.category || "미분석"}</div>
      )}
      <form className="chat-form" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input placeholder="메시지를 입력하세요…" value={text} onChange={(e) => setText(e.target.value)}
          aria-label="메시지" maxLength={2000} />
        <button disabled={busy || !text.trim()} aria-label="보내기">↑</button>
      </form>
    </aside>
  );
}

const MENU = [
  { key: "eval", label: "평가 결과" },
  { key: "dashboard", label: "대시보드" },
  { key: "items", label: "문의·리뷰" },
  { key: "new", label: "문의 등록" },
  { key: "orders", label: "주문 조회" },
];

export default function App() {
  const [user, setUser] = useState(undefined); // undefined: 확인 중, null: 로그인 안 함

  useEffect(() => {
    fetch("/api/auth/me").then(async (r) => setUser(r.ok ? await r.json() : null)).catch(() => setUser(null));
    const lost = () => setUser(null);
    window.addEventListener(AUTH_LOST, lost);
    return () => window.removeEventListener(AUTH_LOST, lost);
  }, []);

  if (user === undefined) return <div className="boot muted">불러오는 중…</div>;
  if (!user) return <Login onLogin={setUser} />;
  return <Dashboard user={user} onLogout={async () => {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    setUser(null);
  }} />;
}

function Dashboard({ user, onLogout }) {
  const [view, setView] = useState("eval");
  const [items, setItems] = useState([]);
  const [stats, setStats] = useState(null);
  const [health, setHealth] = useState(null);
  const [selId, setSelId] = useState(null);
  const [filter, setFilter] = useState({ kind: "", category: "", priority_level: "" });
  const [query, setQuery] = useState("");
  const [orderQuery, setOrderQuery] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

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

  const analyzeAll = async () => {
    setBusy(true);
    try { await api("/analyze-pending", { method: "POST" }); await load(); }
    catch (e) { alert(e.message); }
    finally { setBusy(false); }
  };
  const selected = items.find((i) => i.id === selId);
  const openItem = (id) => { setSelId(id); setView("items"); };
  const go = (key) => { setView(key); if (key === "items") setSelId(null); };

  // 헤더 검색: 주문번호면 주문 조회, 아니면 문의 목록에서 고객·요약·본문 검색
  const onSearch = (e) => {
    e.preventDefault();
    const q = query.trim();
    if (/^ORD-\d+$/i.test(q)) { setOrderQuery(q.toUpperCase()); setView("orders"); }
    else { setSelId(null); setView("items"); }
  };
  const q = view === "items" && !/^ORD-/i.test(query.trim()) ? query.trim().toLowerCase() : "";
  const shown = q ? items.filter((i) => [i.customer, i.summary, i.text, i.order_id].some((v) => v?.toLowerCase().includes(q))) : items;
  const urgent = items.filter((i) => ["P1", "P2"].includes(i.priority_level) && i.status !== "resolved").slice(0, 5);

  const title = { eval: "LLM 평가 결과", dashboard: "대시보드", items: selected ? `문의·리뷰 #${selected.id}` : "문의·리뷰", new: "문의 등록", orders: "주문 조회" }[view];
  const pendingBtn = stats?.pending_analysis > 0 && (
    <button onClick={analyzeAll} disabled={busy}>{busy ? "분석 중…" : `미분석 ${stats.pending_analysis}건 분석`}</button>
  );

  return (
    <div className="shell">
      <header className="top">
        <div className="logo"><i />커머스 운영</div>
        <form className="search" onSubmit={onSearch}>
          <input type="search" placeholder="🔍  주문번호(ORD-10001) 또는 고객·내용 검색" value={query}
            onChange={(e) => setQuery(e.target.value)} aria-label="검색" />
        </form>
        <div className="user">
          <span className="analyzer">분석기: {analyzerNow(health)}</span>
          <span className="uname">{user.name}</span>
          <span className="avatar" title={user.email}>{user.name.slice(0, 1)}</span>
          {user.auth !== false && <button className="logout" onClick={onLogout}>로그아웃</button>}
        </div>
      </header>

      <nav className="side" aria-label="메뉴">
        <div className="group">메뉴</div>
        {MENU.map((m) => (
          <a key={m.key} href="#" className={view === m.key ? "on" : ""}
            onClick={(e) => { e.preventDefault(); go(m.key); }}>
            {m.label}
            {m.key === "items" && stats?.urgent > 0 && <span className="count">{stats.urgent}</span>}
          </a>
        ))}
      </nav>

      <main className="work">
        <div className="work-head">
          <div>
            <h1>{title}</h1>
            <div className="crumb">홈 › {MENU.find((m) => m.key === view)?.label}</div>
          </div>
          {(view === "dashboard" || view === "items") && pendingBtn}
        </div>
        {error && <div className="error">{error}</div>}

        {view === "eval" && <EvalResults />}

        {view === "dashboard" && (<>
          <Stats stats={stats} health={health} />
          <div className="panel">
            <h3>지금 처리할 긴급 문의 (P1·P2, 미해결)</h3>
            {urgent.length ? <ItemTable items={urgent} onSelect={openItem} /> : <p className="muted">긴급 문의가 없습니다.</p>}
          </div>
        </>)}

        {view === "items" && (selected ? (
          <Detail item={selected} onChanged={load} onBack={() => setSelId(null)} />
        ) : (<>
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
            {q && <span className="chip">검색: {query} <a href="#" onClick={(e) => { e.preventDefault(); setQuery(""); }}>✕</a></span>}
          </div>
          <ItemTable items={shown} selId={selId} onSelect={setSelId} />
        </>))}

        {view === "new" && <div className="narrow"><NewItem onCreated={(id) => { openItem(id); load(); }} /></div>}

        {view === "orders" && (<>
          <OrderLookup initial={orderQuery} />
          <h3 className="section">전체 주문</h3>
          <OrderList onPick={(id) => setOrderQuery(id)} />
        </>)}
      </main>

      <AgentChat selected={view === "items" ? selected : null} onChanged={load} />
    </div>
  );
}
