# 커머스 운영 대시보드

고객 문의·리뷰를 자동으로 분류·추출·스코어링해 우선순위 순으로 보여주는 운영 도구입니다.

- **백엔드**: FastAPI + SQLite (`backend/`)
- **프론트엔드**: React + Vite (`frontend/`)
- **분석기**: `ANTHROPIC_API_KEY`가 있으면 Claude Haiku 5.5(`claude-haiku-5-5`, 구조화 출력), 없으면 규칙 기반. LLM 호출이 실패해도 규칙 기반으로 대체됩니다.

## 실행 방법

### 백엔드 (포트 8000)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

첫 실행 시 `backend/commerce.db`가 생성되고 샘플 주문 6건, 문의/리뷰 8건이 들어갑니다.

### 프론트엔드 (포트 5173)

```powershell
cd frontend
npm install
npm run dev      # http://localhost:5173 (/api 는 8000 포트로 프록시)
npm run build    # frontend/dist 에 빌드
```

## 환경 변수

| 이름 | 설명 | 기본값 |
|---|---|---|
| `ANTHROPIC_API_KEY` | 설정하면 Claude로 분석 (`backend/.env` 또는 프로젝트 루트 `.env`에 써도 됨). 없으면 `CLAUDE_API_KEY`를 사용 | 없음 (규칙 기반) |
| `COMMERCE_DB` | SQLite 파일 경로 | `backend/commerce.db` |
| `COMMERCE_UPLOADS` | 상품 사진 저장 폴더 | `backend/uploads` |

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태 및 사용 중인 분석기 |
| GET | `/api/items` | 목록 (`kind`, `category`, `status`, `priority_level`, `sort=priority\|recent`) |
| POST | `/api/items` | 문의/리뷰 등록 (`auto_analyze` 기본 true) |
| GET | `/api/items/{id}` | 단건 조회 (연결된 주문 포함) |
| POST | `/api/items/{id}/analyze` | 단건 (재)분석 |
| POST | `/api/items/{id}/answer` | 주문 조회(function calling) + 처리안·고객 답변 초안 생성 (분석된 항목만) |
| POST | `/api/analyze-pending` | 미분석 항목 일괄 분석 |
| PATCH | `/api/items/{id}/status` | 상태 변경 (`open`/`in_progress`/`resolved`) |
| GET | `/api/orders` | 주문 목록 (`customer` 필터) |
| GET | `/api/orders/{order_id}` | 주문 조회 |
| GET | `/api/stats` | 건수·분류·감정 통계 |
| GET / POST | `/api/products` | 상품 목록 / 등록 (콘텐츠 제작) |
| GET / PUT | `/api/products/{id}` | 상품 조회(생성한 콘텐츠 포함) / 수정 (`images`로 사진 순서 변경·삭제) |
| POST | `/api/products/{id}/images` | 사진 업로드 (`{filename, data: base64}`, PNG·JPG·WEBP, 5MB·10장까지) |
| POST | `/api/products/{id}/detail-page` | 상세페이지 문구 생성 (`tone`: 기본·감성·전문·친근) |
| POST | `/api/products/{id}/card-news` | 카드뉴스 문구 생성 (`tone`, `cards`: 3~10장) |
| PUT | `/api/contents/{id}` | 생성한 문구 수정 저장 (저장할 때 다시 검사) |
| DELETE | `/api/contents/{id}` | 생성한 상세페이지·카드뉴스 삭제 (상품·사진은 유지, 204) |

## 분석 결과와 우선순위

문의/리뷰 한 건은 **분류 → 정보 추출 → 루브릭 채점** 3단계로 분석됩니다 (`backend/app/llm.py`, 프롬프트·스키마는 `prompts.py`).
각 단계는 JSON 스키마로 출력이 고정되고, 단계별 소요 시간과 토큰 사용량은 항목의 `extracted.steps`에 기록됩니다.

- **분류**: 배송, 취소·환불, 교환·반품, 불량·파손, 결제·쿠폰, 상품문의, 칭찬, 기타
- **추출**: 주문번호(본문 정규식 우선), 상품, 요청 조치, 감정, 이탈 신호, 부족한 정보, 한 줄 요약
- **루브릭 채점**: money(금전 피해)·time(시간 민감도)·emotion(감정·이탈)·risk(안전·평판) 각 0~3점과 근거

우선순위는 LLM이 아니라 코드(`backend/app/priority.py`)가 계산합니다.

`total = 루브릭 합계(0~12) + 주문 DB 사실 기반 가산점`

| 가산점 | 조건 |
|---|---|
| +2 | 주문 상태가 결제완료·상품준비중인데 취소를 요청 (출고되면 취소 불가) |
| +1~3 | 분류가 배송이고 주문이 배송중인데 주문일로부터 3일 이상 경과 (3~4일 +1, 5~6일 +2, 7일 이상 +3) |

등급은 total ≥ 8 → **P1**, ≥ 5 → **P2**, ≥ 2 → **P3**, 그 외 **P4** 입니다. 근거는 `priority_detail`(`base`, `bonus[{points, reason}]`, `total`, `level`)에 남습니다.
`priority_score`는 목록 정렬용으로 total과 같은 값입니다. 대시보드의 "긴급"은 P1 또는 P2이면서 미해결인 항목입니다.
`urgency`(1~5)는 기존 화면 호환용으로 루브릭 합계에서 파생됩니다(`1 + 합계 // 3`).

API 키가 없거나 LLM 호출이 실패·거절되면 규칙 기반 분석기로 대체되며 (`analyzer`가 `rules` 또는 `rules(fallback)`), 같은 출력 형식과 우선순위 계산을 씁니다.

## 처리안과 고객 답변 초안 (function calling)

상세 화면의 "처리안 생성" 버튼(`POST /api/items/{id}/answer`)은 분석 결과를 바탕으로 주문을 조회하고, 상담원이 할 일과 고객 답변 초안을 만듭니다. 호출 비용이 들기 때문에 자동 분석에는 포함하지 않고 필요할 때만 실행합니다.

- **도구** (`backend/app/shop.py`, `orders` 테이블 조회)
  - `get_order(order_id)`: 주문 1건과 계산값(`days_since_order`, `pre_shipment`)
  - `find_orders_by_customer(customer_name)`: 주문번호가 없을 때 고객 이름으로 주문 목록
- **두 단계 호출** (`llm.answer`)
  1. 도구를 자유롭게 호출하며 주문을 조회합니다. 라운드는 최대 6회이고, 넘으면 오류로 처리합니다.
  2. 조회가 끝나면 `tool_choice: none`과 JSON 스키마로 최종 처리안을 받습니다. 처음부터 스키마를 강제하면 모델이 도구를 건너뛰기 때문입니다.
- **출력**: `order_id`, `order_summary`, `policy_check`, `actions`, `needs_human_review`, `customer_reply`. 도구 호출 기록, 토큰 사용량, 소요 시간과 함께 항목의 `answer` 필드에 저장됩니다.
- 주문번호가 없는 문의는 고객 이름으로 주문을 찾고, 주문이 1건이면 상세를 조회하며 여러 건이면 어느 주문인지 묻는 답변을 씁니다.
- 프롬프트(`ANSWER_PROMPT`)는 FDE에서 가져왔고, Commerce에 없는 반품 정책 도구·결제 승인 내역·배송 예정일·VIP 등급 관련 문장만 고쳤습니다. 정책 판단이 필요하면 "정책 확인 필요"로 남깁니다.
- API 키가 없거나 호출이 실패하면 주문을 코드로 직접 조회해 분류별 기본 처리안을 만들고 `needs_human_review`를 true로 둡니다.
- 항목을 다시 분석하면 이전 처리안은 지워집니다.

## 콘텐츠 제작 (상세페이지·카드뉴스)

화면 상단의 **콘텐츠 제작** 탭에서 상품 정보를 입력하고 사진을 올린 뒤 상세페이지나 카드뉴스를 생성합니다. 미리보기에서 문구를 고치고 PNG로 내려받습니다.

- **역할 분담**: 모델(`claude-haiku-5-5`)은 문구만 만듭니다(structured outputs, `backend/app/content.py`). 디자인은 화면 템플릿이 맡고, PNG 변환은 브라우저(`html-to-image`)가 합니다.
- **출력**: 상세페이지는 860px 폭 세로 이미지 1장(헤드카피, 핵심 포인트, 스토리, 스펙, 사용·관리, FAQ, 구매 전 안내), 카드뉴스는 1080×1080 장별 PNG(표지 → 포인트·정보 → 구매 유도)와 캡션·해시태그입니다.
- **사실 규칙**: 입력에 없는 수치·소재·인증·효능은 쓰지 않습니다. 비워 둔 정보는 `missing_info`로 알려 줍니다.
- **검사(lint)**: 생성하거나 수정해 저장할 때마다 코드로 검사하고, 결과를 `warnings`에 남겨 화면에 경고로 표시합니다.
  - 과장·금지 표현: 최고, 1위, 100%, 완벽, 치료, 예방, 부작용 없음 등. "린넨 100%"처럼 입력에 있는 함량 표기는 제외합니다.
  - 입력에 없는 숫자
- 상품 입력 안의 지시문은 따르지 않습니다.
- API 키가 없거나 호출이 실패·거절되면 입력값으로 템플릿 문구를 채웁니다(`analyzer`가 `rules` 또는 `rules(fallback)`).
- 사진은 `backend/uploads/`(`COMMERCE_UPLOADS`로 변경 가능)에 저장되고 `/uploads/...`로 제공됩니다.

## 평가 결과

분석 품질은 `eval/`의 정답셋으로 측정합니다. 정답셋은 FDE 프로젝트에서 가져왔으며(`eval/data/`), 프롬프트를 고치면서 보는 **eval**과 고칠 때 보지 않고 과적합 여부를 확인하는 **holdout**으로 나뉩니다.

| 파일 | 건수 | 과제 |
|---|---|---|
| `commerce_cls_eval.jsonl` | 72 | 분류 (개발용) |
| `commerce_cls_holdout.jsonl` | 35 | 분류 (검증용) |
| `commerce_score_eval.jsonl` | 48 | 루브릭 채점 (개발용) |
| `commerce_score_holdout.jsonl` | 16 | 루브릭 채점 (검증용) |

**eval과 holdout 사용 규칙**: 두 파일 모두 정답이 들어 있어 형식상 차이는 없습니다. 차이는 쓰는 방법입니다.

- **eval**: 틀린 문항을 보고 프롬프트를 고치는 개선 작업용입니다.
- **holdout**: 프롬프트를 고칠 때 틀린 문항을 보지도, 참고하지도 않습니다. 개선이 eval에만 맞춰진 것(과적합)인지 확인하는 용도라서, 결과 점수만 확인합니다.
- holdout 문항을 보고 프롬프트를 고치면 그때부터 holdout도 eval과 같아집니다. 그때는 새 문항으로 holdout을 다시 만듭니다.
- 현재 holdout은 FDE에서 분리한 그대로입니다. 2026-11-24 오답 분석 때 일부 문항(T004, T012 등)을 열어 봤고, 이를 근거로 프롬프트를 고치지는 않았습니다.

평가 스크립트는 `backend/app/llm.py`의 함수를 직접 호출합니다 (분류는 `classify`, 채점은 `classify → extract → score`). 모델은 `claude-haiku-5-5`입니다.

### 결과 (각 3회 실행 평균, 2026-11-24)

| 과제 | 데이터 | 지표 | 이 프로젝트 | FDE 기준선 |
|---|---|---|---|---|
| 분류 | eval (72) | 정확도 / macro-F1 | **99.5%** / 0.996 | 100% |
| 분류 | holdout (35) | 정확도 / macro-F1 | **98.1%** / 0.982 | 97~100% |
| 채점 | eval (48) | 4항목 전부 일치 / 합계 MAE | **0.70** / 0.30 | 약 0.74 / 약 0.28 |
| 채점 | holdout (16) | 4항목 전부 일치 / 합계 MAE | **0.69** / 0.31 | 약 0.74 / 약 0.28 |

- 분류는 기준선과 같은 수준이고 eval과 holdout 차이가 작아 과적합 징후가 없습니다. 틀린 문항은 "반품 회수 기사 방문 문의" 경계 사례뿐이며 실행마다 답이 바뀌었습니다.
- 채점은 기준선보다 약간 낮지만 실행 간 변동(전부 일치 0.65~0.79) 안입니다. 큰 오차 패턴은 emotion을 낮게 채점하는 경향(편향 약 -0.16)과 리뷰 채널의 time 0/1 불일치입니다.
- holdout 채점은 16건뿐이라 1문항이 약 6%p를 움직입니다. 해석에 주의하세요.
- 분류 1건 약 1.5초, 3단계 채점 약 5.4초(동시 6건 기준)입니다. system 프롬프트는 prompt caching이 적용됩니다.

### 규칙 기반 대체 분석기 (API 키가 없거나 호출이 실패할 때)

| 과제 | 데이터 | 결과 |
|---|---|---|
| 분류 | eval / holdout | 정확도 56.9% / 54.3% |
| 채점 | eval / holdout | 4항목 전부 일치 14.6% / 18.8%, 합계 MAE 2.21 / 2.31 |

대체 분석기는 서비스가 멈추지 않게 하는 용도입니다. 키워드 기반이라 LLM 대비 품질이 크게 낮고 emotion을 특히 낮게 매깁니다(편향 -0.75). 이 상태의 우선순위는 참고용으로만 보세요.

### 재현 방법

```powershell
$env:PYTHONIOENCODING="utf-8"
# 스모크 테스트 (먼저 5문항으로 확인)
backend\.venv\Scripts\python eval\cls_eval.py   --limit 5 --note "스모크"
backend\.venv\Scripts\python eval\score_eval.py --limit 5 --note "스모크"

# 전체 실행 (데이터만 바꿔 holdout도 같은 방식)
backend\.venv\Scripts\python eval\cls_eval.py   --data eval/data/commerce_cls_eval.jsonl   --version v1 --note "변경 내용 메모"
backend\.venv\Scripts\python eval\score_eval.py --data eval/data/commerce_score_eval.jsonl --version v1 --note "변경 내용 메모"

# API 키 없이 규칙 기반 대체 분석기 평가
backend\.venv\Scripts\python eval\cls_eval.py --analyzer rules
```

옵션: `--data`, `--limit`, `--workers`(기본 6), `--version`, `--note`, `--analyzer llm|rules`.
결과는 `eval/results/<타임스탬프>_<과제>_<버전>/`(`predictions.csv`, 분류는 혼동행렬 포함)에 저장되고, `eval/results/experiments.csv`에 한 줄씩 누적됩니다.
평가 실행은 API 비용이 듭니다. 전체 실행 전에 `--limit 5`로 먼저 확인하세요.

## 구조

```
backend/app/   main.py(API) · llm.py(3단계 분석) · prompts.py(프롬프트/스키마) · priority.py(우선순위) · shop.py(주문 조회 도구) · db.py(스키마) · seed.py(샘플 데이터)
eval/           cls_eval.py · score_eval.py · common.py · data/(정답셋) · results/(실험 결과)
frontend/src/  App.jsx · main.jsx · styles.css
```
