#!/usr/bin/env bash
# 처음 한 번 실행하는 설치 스크립트 (macOS·Linux):  bash setup.sh
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
[ -x backend/.venv/bin/python ] || "$PY" -m venv backend/.venv
VPY=backend/.venv/bin/python

"$VPY" -m pip install --upgrade pip
# 정책 검색용 torch는 CPU 빌드를 먼저 설치 (버전은 requirements.txt에서 읽음)
"$VPY" -m pip install "$(grep '^torch==' backend/requirements.txt | tr -d '\r')" --index-url https://download.pytorch.org/whl/cpu
"$VPY" -m pip install -r backend/requirements.txt

if command -v npm >/dev/null 2>&1; then
  (cd frontend && npm install)
else
  echo "npm이 없어 프론트엔드 설치를 건너뜁니다. Node.js를 설치한 뒤 frontend 폴더에서 npm install을 실행하세요."
fi

if [ -f .env ] || [ -f backend/.env ]; then
  echo ".env가 이미 있어 그대로 둡니다."
else
  cp .env.example .env
  echo ".env를 만들었습니다. ANTHROPIC_API_KEY와 TAVILY_API_KEY를 넣으세요."
fi
echo "설치 완료. 실행 방법은 README.md를 참고하세요."
