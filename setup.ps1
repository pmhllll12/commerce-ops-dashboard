# 처음 한 번 실행하는 설치 스크립트 (Windows PowerShell):  .\setup.ps1
# 스크립트 실행이 막혀 있으면 먼저:  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = Join-Path $root "backend\.venv\Scripts\python.exe"
$req = Join-Path $root "backend\requirements.txt"

function Assert-ExitCode($what) {
    if ($LASTEXITCODE -ne 0) { throw "$what 실패 (종료 코드 $LASTEXITCODE)" }
}

if (-not (Test-Path $py)) {
    python -m venv (Join-Path $root "backend\.venv")
    Assert-ExitCode "가상환경 만들기"
}
& $py -m pip install --upgrade pip
Assert-ExitCode "pip 업그레이드"
# 정책 검색용 torch는 CPU 빌드를 먼저 설치 (버전은 requirements.txt에서 읽음)
$torch = (Select-String -Path $req -Pattern "^torch==\S+").Matches[0].Value
& $py -m pip install $torch --index-url https://download.pytorch.org/whl/cpu
Assert-ExitCode "torch 설치"
& $py -m pip install -r $req
Assert-ExitCode "백엔드 패키지 설치"

if (Get-Command npm.cmd -ErrorAction SilentlyContinue) {
    Push-Location (Join-Path $root "frontend")
    try { npm.cmd install; Assert-ExitCode "프론트엔드 패키지 설치" } finally { Pop-Location }
} else {
    Write-Host "npm이 없어 프론트엔드 설치를 건너뜁니다. Node.js를 설치한 뒤 frontend 폴더에서 npm install을 실행하세요."
}

$envFile = Join-Path $root ".env"
if ((Test-Path $envFile) -or (Test-Path (Join-Path $root "backend\.env"))) {
    Write-Host ".env가 이미 있어 그대로 둡니다."
} else {
    Copy-Item (Join-Path $root ".env.example") $envFile
    Write-Host ".env를 만들었습니다. ANTHROPIC_API_KEY와 TAVILY_API_KEY를 넣으세요."
}
Write-Host "설치 완료. 실행 방법은 README.md를 참고하세요."
