import os

from .db import connect

# 로컬 시험용 데모 상담원 계정. 계정이 하나도 없을 때만 만든다.
# 실제로 쓸 때는 `python -m app.auth delete demo@example.com` 으로 지우고 새 계정을 만든다.
# COMMERCE_SEED_DEMO_USER=0 이면 만들지 않는다.
DEMO_USER = ("demo@example.com", "데모 상담원", "demo-commerce-2026")

ORDERS = [
    ("ORD-10001", "김민수", "무선 이어폰 X1", 1, 89000, "배송중", "CJ-5521001", "2026-11-18"),
    ("ORD-10002", "이서연", "린넨 셔츠 (M)", 2, 78000, "배송완료", "CJ-5521002", "2026-11-10"),
    ("ORD-10003", "박지훈", "스테인리스 텀블러", 1, 25000, "결제완료", None, "2026-11-22"),
    ("ORD-10004", "최유나", "공기청정기 A3", 1, 249000, "배송완료", "HJ-8830012", "2026-11-05"),
    ("ORD-10005", "정다은", "요가 매트", 1, 32000, "취소요청", None, "2026-11-20"),
    ("ORD-10006", "김민수", "스마트워치 S2", 1, 159000, "상품준비중", None, "2026-11-21"),
]

ITEMS = [
    ("inquiry", "김민수", "ORD-10001 이어폰 3일째 배송중인데 언제 도착하나요? 너무 늦어서 짜증납니다."),
    ("inquiry", "이서연", "ORD-10002 셔츠가 사이즈가 안 맞아요. L로 교환 가능한가요?"),
    ("review", "최유나", "공기청정기 받았는데 작동 중에 소음이 심하고 전원이 자꾸 꺼져요. 불량인 것 같습니다. 최악이에요. ORD-10004"),
    ("inquiry", "박지훈", "ORD-10003 카드 결제가 두 번 됐어요! 중복 결제 바로 취소해주세요."),
    ("review", "정다은", "요가 매트 디자인도 예쁘고 두께도 적당해서 매우 만족합니다. 추천해요!"),
    ("inquiry", "정다은", "주문 ORD-10005 취소하고 환불 받고 싶어요. 아직 안 보냈죠?"),
    ("inquiry", "한지민", "블랙 텀블러 재입고 언제 되나요?"),
    ("review", "김민수", "이어폰 음질 괜찮은데 케이스가 살짝 긁혀서 왔어요. ORD-10001"),
]


def seed_if_empty() -> None:
    with connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
            conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)", ORDERS)
        if conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0:
            conn.executemany("INSERT INTO items (kind, customer, text) VALUES (?,?,?)", ITEMS)
        if (os.getenv("COMMERCE_SEED_DEMO_USER", "1") != "0"
                and conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0):
            from .auth import create_user
            create_user(conn, *DEMO_USER)
