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
| `ANTHROPIC_API_KEY` | 설정하면 Claude로 분석 | 없음 (규칙 기반) |
| `COMMERCE_DB` | SQLite 파일 경로 | `backend/commerce.db` |

## API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태 및 사용 중인 분석기 |
| GET | `/api/items` | 목록 (`kind`, `category`, `status`, `sort=priority\|recent`) |
| POST | `/api/items` | 문의/리뷰 등록 (`auto_analyze` 기본 true) |
| GET | `/api/items/{id}` | 단건 조회 (연결된 주문 포함) |
| POST | `/api/items/{id}/analyze` | 단건 (재)분석 |
| POST | `/api/analyze-pending` | 미분석 항목 일괄 분석 |
| PATCH | `/api/items/{id}/status` | 상태 변경 (`open`/`in_progress`/`resolved`) |
| GET | `/api/orders` | 주문 목록 (`customer` 필터) |
| GET | `/api/orders/{order_id}` | 주문 조회 |
| GET | `/api/stats` | 건수·분류·감정 통계 |

## 분석 결과와 우선순위 점수

각 항목은 분류(배송, 환불/반품, 교환, 상품불량, 결제, 상품문의, 칭찬, 기타), 감정, 긴급도(1~5), 주문번호(`ORD-숫자`), 요청 조치, 한 줄 요약으로 분석됩니다.

우선순위 점수(0~100) = 긴급도 × 10 + 분류 가중치 + 감정 가중치 + 문의 가산(+10). 70점 이상이고 미해결이면 대시보드에서 "긴급"으로 집계됩니다.

## 구조

```
backend/app/   main.py(API) · llm.py(분석/점수) · db.py(스키마) · seed.py(샘플 데이터)
frontend/src/  App.jsx · main.jsx · styles.css
```
