"""콘텐츠 제작 API: 상품 등록·사진 업로드, 상세페이지·카드뉴스 문구 생성·수정. (기존 CS API와 분리된 경로)"""
import base64
import binascii
import json
import os
import uuid
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import content
from .db import connect

UPLOAD_DIR = Path(os.getenv("COMMERCE_UPLOADS", Path(__file__).resolve().parent.parent / "uploads"))
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES = 10
_MAGIC = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}

router = APIRouter(prefix="/api")


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    price: Optional[int] = Field(None, ge=0, le=100_000_000)
    category: str = Field("", max_length=50)
    features: str = Field("", max_length=2000)
    materials: str = Field("", max_length=500)
    sizes: str = Field("", max_length=500)
    care: str = Field("", max_length=1000)
    target: str = Field("", max_length=200)
    notes: str = Field("", max_length=1000)
    images: Optional[list[str]] = None  # 수정 시 순서 변경·삭제용 (이미 올린 사진 URL만 허용)


class ImageIn(BaseModel):
    filename: str = Field("", max_length=200)
    data: str = Field(min_length=1)  # base64 (data URL 접두어 허용)


class GenerateIn(BaseModel):
    tone: Literal["기본", "감성", "전문", "친근"] = "기본"
    cards: int = Field(6, ge=3, le=10)  # 카드뉴스 장수


class ContentEditIn(BaseModel):
    data: dict


def _product(conn, pid: int) -> dict:
    row = conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if not row:
        raise HTTPException(404, "product not found")
    d = dict(row)
    d["images"] = json.loads(d["images"] or "[]")
    return d


def _content(conn, cid: int) -> dict:
    row = conn.execute("SELECT * FROM contents WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(404, "content not found")
    d = dict(row)
    d["data"], d["warnings"] = json.loads(d["data"]), json.loads(d["warnings"])
    return d


@router.get("/products")
def list_products():
    with connect() as conn:
        return [_product(conn, r["id"]) for r in conn.execute("SELECT id FROM products ORDER BY id DESC")]


@router.post("/products", status_code=201)
def create_product(body: ProductIn):
    f = body.model_dump(exclude={"images"})
    with connect() as conn:
        cur = conn.execute(f"INSERT INTO products ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", list(f.values()))
        return _product(conn, cur.lastrowid)


@router.get("/products/{pid}")
def get_product(pid: int):
    with connect() as conn:
        p = _product(conn, pid)
        rows = conn.execute("SELECT id FROM contents WHERE product_id = ? ORDER BY id DESC", (pid,)).fetchall()
        p["contents"] = [_content(conn, r["id"]) for r in rows]
        return p


@router.put("/products/{pid}")
def update_product(pid: int, body: ProductIn):
    with connect() as conn:
        cur = _product(conn, pid)
        f = body.model_dump(exclude={"images"})
        if body.images is not None:
            if not set(body.images) <= set(cur["images"]):
                raise HTTPException(400, "이미 올린 사진만 남기거나 순서를 바꿀 수 있습니다.")
            f["images"] = json.dumps(body.images)
        conn.execute(f"UPDATE products SET {', '.join(k + '=?' for k in f)}, updated_at=datetime('now') WHERE id=?",
                     [*f.values(), pid])
        return _product(conn, pid)


@router.post("/products/{pid}/images", status_code=201)
def upload_image(pid: int, body: ImageIn):
    raw = body.data.split(",", 1)[1] if body.data.startswith("data:") else body.data
    try:
        blob = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "base64 형식이 아닙니다.")
    if len(blob) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "사진은 5MB 이하만 올릴 수 있습니다.")
    ext = next((e for m, e in _MAGIC.items() if blob.startswith(m)), None)
    if ext == ".webp" and blob[8:12] != b"WEBP":
        ext = None
    if not ext:
        raise HTTPException(415, "PNG, JPG, WEBP 사진만 올릴 수 있습니다.")
    with connect() as conn:
        p = _product(conn, pid)
        if len(p["images"]) >= MAX_IMAGES:
            raise HTTPException(400, f"사진은 {MAX_IMAGES}장까지 올릴 수 있습니다.")
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        name = f"p{pid}_{uuid.uuid4().hex[:12]}{ext}"  # 원래 파일명은 경로에 쓰지 않는다
        (UPLOAD_DIR / name).write_bytes(blob)
        images = p["images"] + [f"/uploads/{name}"]
        conn.execute("UPDATE products SET images=?, updated_at=datetime('now') WHERE id=?", (json.dumps(images), pid))
        return _product(conn, pid)


def _generate(pid: int, kind: str, body: GenerateIn) -> dict:
    with connect() as conn:
        p = _product(conn, pid)
    data, analyzer, _usage = content.generate(kind, p, body.tone, body.cards)  # DB 연결 밖에서 호출 (LLM 대기)
    warnings = content.lint(data, p)
    with connect() as conn:
        cur = conn.execute("INSERT INTO contents (product_id, kind, tone, data, warnings, analyzer) VALUES (?,?,?,?,?,?)",
                           (pid, kind, body.tone, content.dumps(data), content.dumps(warnings), analyzer))
        return _content(conn, cur.lastrowid)


@router.post("/products/{pid}/detail-page", status_code=201)
def generate_detail_page(pid: int, body: GenerateIn = GenerateIn()):
    """상세페이지 문구 생성 (헤드카피·포인트·스펙·FAQ 등). 결과의 warnings 는 금지 표현·입력에 없는 숫자."""
    return _generate(pid, "detail", body)


@router.post("/products/{pid}/card-news", status_code=201)
def generate_card_news(pid: int, body: GenerateIn = GenerateIn()):
    """카드뉴스 문구 생성 (카드별 제목·본문, 캡션, 해시태그)."""
    return _generate(pid, "cardnews", body)


@router.put("/contents/{cid}")
def edit_content(cid: int, body: ContentEditIn):
    """사용자가 수정한 문구 저장. 저장할 때 다시 검사한다."""
    with connect() as conn:
        c = _content(conn, cid)
        try:
            data = content.validate_data(c["kind"], body.data)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        warnings = content.lint(data, _product(conn, c["product_id"]))
        conn.execute("UPDATE contents SET data=?, warnings=?, updated_at=datetime('now') WHERE id=?",
                     (content.dumps(data), content.dumps(warnings), cid))
        return _content(conn, cid)


@router.delete("/contents/{cid}", status_code=204)
def delete_content(cid: int):
    """만든 상세페이지·카드뉴스 하나를 지운다. 상품과 사진은 그대로 둔다."""
    with connect() as conn:
        _content(conn, cid)  # 없으면 404
        conn.execute("DELETE FROM contents WHERE id=?", (cid,))
