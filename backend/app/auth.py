"""상담원 로그인: 계정·세션 저장, 비밀번호 확인, 로그인 API, 접근 제한 미들웨어.

- 비밀번호는 PBKDF2-SHA256(20만 회) + 솔트 해시로만 저장한다.
- 세션 토큰은 쿠키(HttpOnly, SameSite=Lax)로만 주고, DB에는 토큰의 SHA-256 해시만 저장한다.
- 같은 이메일로 5번 틀리면 5분 동안 로그인을 막는다(서버 메모리).
- `COMMERCE_AUTH=off` 이면 로그인 없이 모든 API를 쓸 수 있다(로컬 개발·스크립트용).
- 심사용 링크: `COMMERCE_JUDGE_KEY`(24자 이상)와 `COMMERCE_JUDGE_EMAIL`을 설정하면
  `/api/auth/link?key=<키>`를 연 사람을 그 계정으로 로그인시키고 첫 화면으로 보낸다. 키가 없으면 꺼져 있다.

계정 관리 (backend 폴더에서):
    .venv\\Scripts\\python -m app.auth add-user me@example.com 홍길동   # 비밀번호는 입력창에서
    .venv\\Scripts\\python -m app.auth list
    .venv\\Scripts\\python -m app.auth delete demo@example.com
"""
import getpass
import hashlib
import hmac
import os
import re
import secrets
import sys
import threading
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .db import connect

COOKIE = "commerce_sid"
SESSION_TTL = 60 * 60 * 12          # 일반 로그인: 12시간
REMEMBER_TTL = 60 * 60 * 24 * 30    # 로그인 상태 유지: 30일
MAX_FAILS, LOCK_SECONDS = 5, 5 * 60
ITERATIONS = 200_000
MIN_PASSWORD = 8
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PUBLIC_PATHS = {"/api/health", "/api/auth/login", "/api/auth/link"}
MIN_LINK_KEY = 24

_fails: dict[str, tuple[int, float]] = {}
_lock = threading.Lock()


def enabled() -> bool:
    return os.getenv("COMMERCE_AUTH", "on").lower() not in ("off", "0", "false")


def _secure_cookie() -> bool:
    return os.getenv("COMMERCE_COOKIE_SECURE", "0").lower() in ("1", "true", "on")


# ---------------------------------------------------------------- 계정
def hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return salt, digest.hex()


def create_user(conn, email: str, name: str, password: str) -> None:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise ValueError("이메일 형식이 올바르지 않습니다.")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
    salt, h = hash_password(password)
    conn.execute(
        "INSERT INTO users (email, name, salt, pw_hash) VALUES (?,?,?,?) "
        "ON CONFLICT(email) DO UPDATE SET name=excluded.name, salt=excluded.salt, pw_hash=excluded.pw_hash",
        (email, name.strip() or email, salt, h),
    )
    # 비밀번호를 바꾸면 그 계정의 기존 세션은 모두 끊는다
    conn.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE email = ?)", (email,))


def verify(email: str, password: str) -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not row:
        hash_password(password)  # 없는 계정이어도 비슷한 시간이 걸리게
        return None
    _, h = hash_password(password, row["salt"])
    return dict(row) if hmac.compare_digest(h, row["pw_hash"]) else None


# ---------------------------------------------------------------- 세션
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(user_id: int, ttl: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?,?,?)",
                     (_token_hash(token), user_id, now + ttl))
    return token


def session_user(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT u.id, u.email, u.name FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at >= ?", (_token_hash(token), int(time.time()))
        ).fetchone()
    return dict(row) if row else None


def end_session(token: Optional[str]) -> None:
    if token:
        with connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


# ---------------------------------------------------------------- 미들웨어
async def require_login(request: Request, call_next):
    """/api/* 는 로그인한 상담원만. 로그인 안 했으면 401."""
    path = request.url.path
    if request.method == "OPTIONS" or not path.startswith("/api/") or path in PUBLIC_PATHS:
        return await call_next(request)
    if not enabled():
        request.state.user = {"id": 0, "email": "local", "name": "로컬 개발"}
        return await call_next(request)
    user = session_user(request.cookies.get(COOKIE))
    if not user:
        return JSONResponse({"detail": "로그인이 필요합니다."}, status_code=401)
    request.state.user = user
    return await call_next(request)


# ---------------------------------------------------------------- API
router = APIRouter(prefix="/api/auth")


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)
    remember: bool = False


@router.post("/login")
def login(body: LoginIn, response: Response):
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "이메일 형식을 확인해 주세요.")
    now = time.time()
    with _lock:
        cnt, first = _fails.get(email, (0, now))
        if now - first > LOCK_SECONDS:
            cnt, first = 0, now
        if cnt >= MAX_FAILS:
            wait = int(LOCK_SECONDS - (now - first)) // 60 + 1
            raise HTTPException(429, f"로그인에 여러 번 실패했습니다. 약 {wait}분 뒤에 다시 시도해 주세요.")

    user = verify(email, body.password)
    if not user:
        with _lock:
            _fails[email] = (cnt + 1, first)
            left = MAX_FAILS - cnt - 1
        msg = "이메일 또는 비밀번호가 올바르지 않습니다."
        if 0 < left <= 2:
            msg += f" ({left}번 더 틀리면 5분 동안 잠깁니다)"
        raise HTTPException(401, msg)

    with _lock:
        _fails.pop(email, None)
    ttl = REMEMBER_TTL if body.remember else SESSION_TTL
    token = new_session(user["id"], ttl)
    response.set_cookie(COOKIE, token, max_age=ttl if body.remember else None, httponly=True,
                        samesite="lax", secure=_secure_cookie(), path="/")
    return {"email": user["email"], "name": user["name"]}


def _link_config() -> Optional[tuple[str, str]]:
    key = os.getenv("COMMERCE_JUDGE_KEY", "")
    email = os.getenv("COMMERCE_JUDGE_EMAIL", "").strip().lower()
    return (key, email) if len(key) >= MIN_LINK_KEY and email else None


@router.get("/link")
def link_login(key: str = ""):
    """심사용 링크: 키가 맞으면 지정 계정으로 세션을 만들고 첫 화면으로 보낸다.
    키가 틀리거나 기능이 꺼져 있으면 세션 없이 첫 화면(로그인 화면)으로 보낸다."""
    cfg = _link_config()
    resp = RedirectResponse("/", status_code=303)
    if not cfg or not hmac.compare_digest(key.encode(), cfg[0].encode()):
        return resp
    with connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE email = ?", (cfg[1],)).fetchone()
    if not row:
        return resp
    token = new_session(row["id"], SESSION_TTL)
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=_secure_cookie(), path="/")
    return resp


@router.post("/logout")
def logout(request: Request, response: Response):
    end_session(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    u = request.state.user
    return {"email": u["email"], "name": u["name"], "auth": enabled()}


# ---------------------------------------------------------------- 명령줄
def _cli(argv: list[str]) -> None:
    from .db import init_db
    init_db()
    usage = "사용법: python -m app.auth add-user EMAIL 이름 | list | delete EMAIL"
    if not argv:
        sys.exit(usage)
    cmd, args = argv[0], argv[1:]
    with connect() as conn:
        if cmd == "add-user" and len(args) == 2:
            pw = getpass.getpass("비밀번호: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
            if sys.stdin.isatty() and pw != getpass.getpass("비밀번호 확인: "):
                sys.exit("비밀번호가 서로 다릅니다.")
            try:
                create_user(conn, args[0], args[1], pw)
            except ValueError as e:
                sys.exit(str(e))
            print(f"{args[0].lower()} 계정을 저장했습니다.")
        elif cmd == "list" and not args:
            for r in conn.execute("SELECT email, name, created_at FROM users ORDER BY id"):
                print(f"{r['email']}\t{r['name']}\t{r['created_at']}")
        elif cmd == "delete" and len(args) == 1:
            n = conn.execute("DELETE FROM users WHERE email = ?", (args[0].lower(),)).rowcount
            print(f"{n}개 계정을 지웠습니다.")
        else:
            sys.exit(usage)


if __name__ == "__main__":
    _cli(sys.argv[1:])
