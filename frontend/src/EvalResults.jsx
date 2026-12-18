import { CAVEATS, DATASETS, EVAL_META, HEADLINES, PROGRESS, RULE_FALLBACK } from "./evalResults.js";

const pct = (v) => `${v.toFixed(1)}%`;
const delta = (a, b) => `${a - b >= 0 ? "+" : ""}${(a - b).toFixed(1)}%p`;

function Headline({ h }) {
  return (
    <div className={`ev-tile ${h.pending ? "pending" : ""}`}>
      <div className="ev-tile-label">{h.label}</div>
      <div className="ev-tile-value">{pct(h.value)}</div>
      <div className="ev-tile-metric">{h.metric} · {h.split}</div>
      <div className="ev-tile-delta">
        <span className="up" aria-hidden="true">▲</span> {delta(h.value, h.from.value)}
        <span className="muted"> ({h.from.label} {pct(h.from.value)} 대비)</span>
      </div>
      <div className="ev-tile-sub">{h.pending && <span className="ev-tag">검증 전</span>}{h.sub}</div>
    </div>
  );
}

function ProgressChart({ p }) {
  return (
    <section className="panel ev-chart" aria-label={`${p.title} 개선 과정`}>
      <h3>{p.title}</h3>
      <div className="ev-chart-meta">{p.metric} · {p.split}</div>
      <ul className="ev-bars">
        {p.rows.map((r) => (
          <li key={r.label} className={r.current ? "current" : ""}
            title={`${r.label}: ${pct(r.value)}${r.runs ? ` (${r.runs}회)` : " (3회 평균)"}`}>
            <span className="ev-bar-label">{r.label}{r.runs && <small className="muted"> · {r.runs}회</small>}</span>
            <span className="ev-bar-track">
              <span className="ev-bar-fill" style={{ width: `${r.value}%` }} />
            </span>
            <span className="ev-bar-value">{pct(r.value)}</span>
          </li>
        ))}
      </ul>
      <p className="ev-note">{p.note}</p>
    </section>
  );
}

export default function EvalResults() {
  return (
    <div className="ev">
      <p className="ev-lead">
        LLM 단계마다 경계 사례·혼동 사례·인젝션 문항을 넣은 정답셋을 만들어 측정했습니다.
        큰 숫자는 프롬프트를 고칠 때 보지 않은 <b>holdout</b> 점수이고, 별도 표기가 없으면 <b>3회 반복 평균</b>입니다.
        <span className="muted"> 모델 {EVAL_META.model} · 기준일 {EVAL_META.updated}</span>
      </p>

      <div className="ev-tiles">{HEADLINES.map((h) => <Headline key={h.key} h={h} />)}</div>

      <h3 className="section">개선 과정 <small className="muted">진한 막대가 현재 서비스 버전</small></h3>
      <div className="ev-grid">{PROGRESS.map((p) => <ProgressChart key={p.key} p={p} />)}</div>

      <div className="ev-grid">
        <section className="panel">
          <h3>LLM 실패 시 규칙 기반 대체와 비교</h3>
          <table className="mini ev-table">
            <thead><tr><th>과제</th><th>LLM</th><th>규칙 기반</th><th>데이터</th></tr></thead>
            <tbody>
              {RULE_FALLBACK.map((r) => (
                <tr key={r.task}><td>{r.task}</td><td><b>{r.llm}</b></td><td>{r.rules}</td><td className="muted">{r.note}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="ev-note">API 키가 없거나 호출이 실패·거절되어도 서비스가 멈추지 않도록 규칙 기반으로 넘어갑니다. 품질 차이가 커서 이때의 우선순위는 참고용입니다.</p>
        </section>

        <section className="panel">
          <h3>평가셋과 운영 규칙</h3>
          <table className="mini ev-table">
            <thead><tr><th>과제</th><th>eval(dev)</th><th>holdout</th></tr></thead>
            <tbody>
              {DATASETS.map((d) => (
                <tr key={d.task}><td>{d.task}</td><td>{d.dev}건</td><td>{d.holdout}건</td></tr>
              ))}
            </tbody>
          </table>
          <ul className="ev-list">
            <li>eval은 틀린 문항을 보고 프롬프트를 고치는 데, holdout은 점수 확인에만 씁니다.</li>
            <li>holdout을 보고 고치면 그 holdout은 버리고 새 문항으로 다시 만듭니다.</li>
            <li>정답 라벨은 사람 확인을 거쳐서만 수정합니다.</li>
          </ul>
        </section>
      </div>

      <section className="panel">
        <h3>해석할 때 주의할 점</h3>
        <ul className="ev-list">{CAVEATS.map((c) => <li key={c}>{c}</li>)}</ul>
      </section>
    </div>
  );
}
