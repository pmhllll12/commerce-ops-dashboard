// 평가 결과 요약 (심사·소개용 첫 화면)
// 출처: README.md "평가 > 결과" 표와 eval/results/*_experiments.csv. 값을 바꿀 때는 두 곳을 함께 맞춘다.
// eval(dev) = 틀린 문항을 보고 프롬프트를 고친 개선용, holdout = 고칠 때 보지 않고 점수만 확인한 검증용.

export const EVAL_META = {
  model: "claude-haiku-5-5",
  updated: "2026-12-23",
};

// 첫 줄 수치 카드: 현재 서비스 버전의 holdout 점수
export const HEADLINES = [
  { key: "cls", label: "문의 분류", metric: "정확도", value: 97.3, split: "holdout 100건",
    sub: "eval 300건 98.7%", from: { label: "이전 v5", value: 94.0 } },
  { key: "extract", label: "정보 추출", metric: "8개 항목 전부 일치", value: 94.3, split: "holdout 100건",
    sub: "eval 200건 90.7%", from: { label: "v1", value: 32.7 } },
  { key: "score", label: "우선순위 루브릭 채점", metric: "4개 항목 전부 일치", value: 79.3, split: "holdout 100건",
    sub: "eval 200건 84.5% · 합계 오차 0.29점", from: { label: "v3", value: 66.0 } },
  { key: "policy", label: "이용정책 검색", metric: "정답 조항 1위", value: 87.5, split: "holdout 40건",
    sub: "dev 100건 89.0%", from: { label: "FDE 구성", value: 75.0 } },
  { key: "answer", label: "처리안 정책 판정", metric: "판정 정확도", value: 97.5, split: "holdout_v2 40건",
    sub: "eval 100건 93.0% · 근거 없는 단정 9.2%", from: { label: "이전 v3", value: 91.7 } },
  { key: "chat", label: "Agent 채팅", metric: "통과율", value: 94.0, split: "holdout_v2 50건",
    sub: "eval 120건 98.6% · 이전 v5 holdout_v2 96.0%", from: { label: "규칙 기반", value: 74.0 } },
];

// 과제별 개선 과정. current = 현재 서비스 버전. runs = 반복 횟수(표기 안 하면 3회 평균)
export const PROGRESS = [
  {
    key: "cls", title: "문의 분류", metric: "정확도 (%)", split: "holdout_v3 100건, 3회 평균",
    rows: [
      { label: "v5 구조화 + 판정 규칙", value: 94.0 },
      { label: "v6 + 판정 규칙 범위 조정 (현재)", value: 97.3, current: true },
    ],
    note: "기법 실험 A0~A8: 구조화 프롬프트 +5.2%p, 헷갈리는 경우의 판정 규칙 +3.8%p, 근거 먼저 +2.5%p. few-shot·effort medium·3회 다수결은 효과 미미.",
  },
  {
    key: "extract", title: "정보 추출", metric: "8개 항목 전부 일치 (%)", split: "eval 200건, 3회 평균",
    rows: [
      { label: "v1 (이전 서비스)", value: 30.3 },
      { label: "X1 구조화 프롬프트", value: 79.3 },
      { label: "X2 + 코드 후처리", value: 89.3 },
      { label: "v2 + 주문번호 보정 (현재)", value: 90.7, current: true },
      { label: "X4 + few-shot 경계 사례", value: 89.2 },
      { label: "X5 + 분석 먼저 (40% 느림)", value: 88.2 },
    ],
    note: "구조화 프롬프트 +49.0%p, 코드 후처리 +10.0%p가 결정적. few-shot·분석 먼저·effort medium은 오히려 조금 낮아 채택하지 않음. holdout: v1 32.7% → v2 94.3%, 인젝션 문항 25% → 100%.",
  },
  {
    key: "score", title: "우선순위 루브릭 채점", metric: "4개 항목 전부 일치 (%)", split: "holdout_v2 100건, 3회 평균",
    rows: [
      { label: "v3 점수 직접 채점", value: 66.0 },
      { label: "B5 규칙 보강", value: 74.0 },
      { label: "v4 사실 추출 → 코드 규칙", value: 77.3 },
      { label: "v5 + 기한 정의 보강 (현재)", value: 79.3, current: true },
    ],
    note: "점수를 LLM이 직접 매기는 대신 사실만 뽑고 점수는 코드 규칙으로 계산하는 프롬프트 체이닝이 가장 효과적. 기법 실험 B0~B10.",
  },
  {
    key: "policy", title: "이용정책 검색", metric: "최종 정답률 (%)", split: "holdout 40건 (임계값은 dev에서 고정)",
    rows: [
      { label: "FDE 구성 (e5-small + 리랭커)", value: 75.0 },
      { label: "bge-m3 벡터만", value: 75.0 },
      { label: "bge-m3 하이브리드 + 리랭커 (현재)", value: 87.5, current: true },
    ],
    note: "정답 조항이 1위로 나오거나, 관련 조항이 없는 문항에서 \"관련 조항 없음\"을 낸 비율. 검색 1건 약 1.7초.",
  },
  {
    key: "answer", title: "처리안 정책 판정", metric: "판정 정확도 (%)", split: "eval 100건, Claude Code 경로 (2026-12-22 라벨)",
    rows: [
      { label: "A0 정책 도구 없음", value: 36.0, runs: 1 },
      { label: "A2 정책 사전 주입", value: 47.0, runs: 1 },
      { label: "A1 정책 검색 도구", value: 51.0, runs: 1 },
      { label: "A5 + 수령일·검수 규칙", value: 68.7, runs: 1 },
      { label: "A7 + 근거·범위 규칙", value: 74.0, runs: 1 },
      { label: "A8 + 안내 규칙", value: 83.7 },
      { label: "v3 = A9 + 반품 제한 조항 확인", value: 89.2 },
      { label: "A10 + 근거·표현 규칙", value: 91.0 },
      { label: "A11 + 판정 범위 규칙", value: 91.0 },
      { label: "v4 = A12 + 지시문 조건·전자제품 보정 (현재)", value: 93.0, current: true },
    ],
    note: "holdout_v2 40건 3회 평균: A9 91.7% → A12 97.5%. 근거 없는 단정 eval 12.5% → 6.3%. 검색되지 않은 조항 인용 0%(모든 변형).",
  },
  {
    key: "chat", title: "Agent 채팅", metric: "통과율 (%)", split: "holdout_v2 50건, 2026-12-23 측정",
    rows: [
      { label: "규칙 기반 (12-23 보완)", value: 74.0, runs: 1 },
      { label: "v5 (이전 서비스)", value: 96.0 },
      { label: "v6 + 업무 범위 규칙 보강", value: 95.3 },
      { label: "v8 업무 범위 규칙을 도구 표로 (현재)", value: 94.0, current: true },
    ],
    note: "v5·v6·v8의 차이는 반복 실행 편차 안. v8은 점수가 아니라 동작을 고친 변경으로, v5가 코드·번역 같은 업무 밖 요청에 답하던 문제와 v6가 영어로 거절하던 문제를 없앰.",
  },
];

export const RULE_FALLBACK = [
  { task: "분류", llm: "97.3%", rules: "54.3%", note: "규칙 쪽은 이전 holdout 35건" },
  { task: "정보 추출", llm: "94.3%", rules: "27.0%", note: "holdout 100건" },
  { task: "루브릭 채점", llm: "79.3%", rules: "15.0%", note: "holdout_v2 100건" },
  { task: "Agent 채팅", llm: "94.0%", rules: "74.0%", note: "holdout_v2 50건" },
];

export const DATASETS = [
  { task: "분류", dev: 300, holdout: 100 },
  { task: "루브릭 채점", dev: 200, holdout: 100 },
  { task: "정보 추출", dev: 200, holdout: 100 },
  { task: "정책 검색", dev: 100, holdout: 40 },
  { task: "처리안", dev: 100, holdout: 40 },
  { task: "Agent 채팅", dev: 120, holdout: 50 },
];

export const CAVEATS = [
  "분류 holdout_v3는 eval 오답 유형을 안 뒤 작성해 경계 사례에 치우쳐 있어, 개선 폭이 크게 잡혔을 수 있습니다.",
  "채점 holdout_v2는 v4·v5 두 번의 선택에 쓰였습니다. 채점을 다시 튜닝하면 새 holdout을 먼저 만듭니다.",
  "처리안 A0~A7은 1회 실행 값이고, A8~A12는 3회 평균입니다. holdout_v2는 A12 선택에 한 번 쓰였고, 기존 holdout보다 쉬운 편입니다(A9 기준 85.0% vs 91.7%).",
  "Agent 채팅 holdout_v2는 v5·v6·v8 비교에 쓰였고, 현재 버전 v8의 점수가 v5보다 2.0%p 낮습니다(150건 중 3건 차이).",
  "채점·추출·처리안·Agent 채팅은 Claude Code 헤드리스 경로 결과라 같은 경로 결과끼리만 비교합니다.",
];
