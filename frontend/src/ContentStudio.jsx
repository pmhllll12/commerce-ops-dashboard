import { useCallback, useEffect, useRef, useState } from "react";
import { toPng } from "html-to-image";

const api = async (path, opts) => {
  const res = await fetch(`/api${path}`, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!res.ok) {
    let msg = await res.text();
    try { msg = JSON.parse(msg).detail ?? msg; } catch { /* 원문 그대로 */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return res.status === 204 ? null : res.json();
};

const EMPTY = { name: "", price: "", category: "", features: "", materials: "", sizes: "", care: "", target: "", notes: "" };
const FIELDS = [
  ["name", "상품명 *", "input"], ["price", "판매가(원)", "input"], ["category", "카테고리", "input"],
  ["features", "특징 (한 줄에 하나)", "area"], ["materials", "소재·구성", "input"], ["sizes", "사이즈·용량", "input"],
  ["care", "사용·관리 방법", "area"], ["target", "추천 대상", "input"], ["notes", "주의사항·기타", "area"],
];
const TONES = ["기본", "감성", "전문", "친근"];
const KIND = { detail: "상세페이지", cardnews: "카드뉴스" };
const LABELS = {
  headline: "헤드카피", subheadline: "서브카피", points: "핵심 포인트", story: "스토리", specs: "스펙", usage_care: "사용·관리",
  faq: "FAQ", notice: "구매 전 안내", cards: "카드", caption: "캡션", hashtags: "해시태그",
  title: "제목", body: "본문", bullets: "목록 항목", label: "항목·꼬리표", value: "내용", q: "질문", a: "답변", role: "역할",
};

const readAsDataURL = (file) => new Promise((ok, fail) => {
  const r = new FileReader();
  r.onload = () => ok(r.result);
  r.onerror = () => fail(r.error);
  r.readAsDataURL(file);
});

async function downloadPng(node, filename, pixelRatio = 1) {
  const url = await toPng(node, { pixelRatio, cacheBust: true });
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
}

// ------------------------------------------------------------------ 상품 입력
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const MAX_IMAGES = 10;
const MAX_IMAGE_MB = 5;

function ProductForm({ product, onSaved }) {
  const [f, setF] = useState(EMPTY);
  const [pending, setPending] = useState([]); // 새 상품 등록 전에 고른 사진 [{file, url}]
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    setF(product ? Object.fromEntries(Object.keys(EMPTY).map((k) => [k, product[k] ?? ""])) : EMPTY);
    setPending((old) => { old.forEach((p) => URL.revokeObjectURL(p.url)); return []; });
    setErr("");
  }, [product?.id]); // eslint-disable-line react-hooks/exhaustive-deps -- 사진 업로드 후 다시 불러와도 입력 중인 값은 유지

  const body = () => ({ ...f, price: f.price === "" ? null : Number(String(f.price).replace(/[^\d]/g, "")) });
  const sendImages = async (pid, files) => {
    for (const file of files) {
      await api(`/products/${pid}/images`, { method: "POST", body: JSON.stringify({ filename: file.name, data: await readAsDataURL(file) }) });
    }
  };
  const save = async () => {
    setBusy(true); setErr("");
    let pid = product?.id;
    try {
      if (product) {
        await api(`/products/${product.id}`, { method: "PUT", body: JSON.stringify(body()) });
      } else {
        pid = (await api("/products", { method: "POST", body: JSON.stringify(body()) })).id;
        await sendImages(pid, pending.map((p) => p.file));  // 등록과 함께 고른 사진도 올린다
      }
      onSaved(pid);
    } catch (e) {
      setErr(pid && !product ? `상품은 등록됐지만 사진 업로드에 실패했습니다: ${e.message}` : e.message);
      if (pid) onSaved(pid);
    } finally { setBusy(false); }
  };
  const pick = async (files) => {
    const current = product ? product.images.length : pending.length;
    const bad = files.find((x) => !IMAGE_TYPES.includes(x.type) || x.size > MAX_IMAGE_MB * 1024 * 1024);
    if (bad) return setErr(`${bad.name}: PNG·JPG·WEBP, ${MAX_IMAGE_MB}MB 이하만 올릴 수 있습니다.`);
    if (current + files.length > MAX_IMAGES) return setErr(`사진은 ${MAX_IMAGES}장까지 올릴 수 있습니다.`);
    setErr("");
    if (!product) {  // 등록 전: 미리보기만 해 두고 등록할 때 함께 올린다
      setPending([...pending, ...files.map((file) => ({ file, url: URL.createObjectURL(file) }))]);
      return;
    }
    setBusy(true);
    try { await sendImages(product.id, files); onSaved(product.id); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const removeImage = async (url) => {
    if (!product) { URL.revokeObjectURL(url); return setPending(pending.filter((p) => p.url !== url)); }
    await api(`/products/${product.id}`, { method: "PUT", body: JSON.stringify({ ...body(), images: product.images.filter((u) => u !== url) }) });
    onSaved(product.id);
  };
  const thumbs = product ? product.images : pending.map((p) => p.url);

  return (
    <div className="panel">
      <div className="row between form-head">
        <h3>{product ? "상품 정보 수정" : "새 상품 등록"}</h3>
        <button onClick={save} disabled={busy || !f.name.trim()} title={f.name.trim() ? "" : "상품명을 입력하세요"}>
          {busy ? "처리 중…" : product ? "저장" : pending.length ? `등록 (사진 ${pending.length}장)` : "등록"}
        </button>
      </div>
      {err && <div className="error">{err}</div>}
      <label className="field">
        <span>사진 ({thumbs.length}/{MAX_IMAGES}) · 첫 번째 사진이 대표 이미지가 됩니다</span>
        <input type="file" accept={IMAGE_TYPES.join(",")} multiple disabled={busy}
          onChange={(e) => { pick([...e.target.files]); e.target.value = ""; }} />
      </label>
      {thumbs.length > 0 && (
        <div className="thumbs">
          {thumbs.map((u) => (
            <div key={u} className="thumb"><img src={u} alt="" /><button className="ghost x" onClick={() => removeImage(u)} title="삭제">×</button></div>
          ))}
        </div>
      )}
      {FIELDS.map(([k, label, type]) => (
        <label key={k} className="field">
          <span>{label}</span>
          {type === "area"
            ? <textarea rows={3} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
            : <input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />}
        </label>
      ))}
      <p className="muted small">입력한 내용만 문구에 쓰입니다. 소재·사이즈처럼 비워 둔 항목은 지어내지 않고 '입력에 없는 정보'로 알려 줍니다.</p>
    </div>
  );
}

// ------------------------------------------------------------------ 문구 편집 (스키마 모양 그대로)
function Editor({ value, onChange, path = "" }) {
  if (typeof value === "string") {
    const long = value.length > 40 || ["body", "story", "caption", "a"].includes(path);
    return long
      ? <textarea rows={2} value={value} onChange={(e) => onChange(e.target.value)} />
      : <input value={value} onChange={(e) => onChange(e.target.value)} />;
  }
  if (Array.isArray(value)) {
    const blank = value.length && typeof value[0] === "object" ? Object.fromEntries(Object.entries(value[0]).map(([k, v]) => [k, k === "role" ? "point" : Array.isArray(v) ? [] : ""])) : "";
    return (
      <div className="list">
        {value.map((v, i) => (
          <div key={i} className="list-item">
            <Editor value={v} path={path} onChange={(nv) => onChange(value.map((x, j) => (j === i ? nv : x)))} />
            <button className="ghost x" title="삭제" onClick={() => onChange(value.filter((_, j) => j !== i))}>×</button>
          </div>
        ))}
        <button className="ghost small" onClick={() => onChange([...value, blank])}>+ 추가</button>
      </div>
    );
  }
  return (
    <div className="obj">
      {Object.entries(value).map(([k, v]) => k === "role"
        ? <select key={k} value={v} onChange={(e) => onChange({ ...value, role: e.target.value })}>
            {["cover", "point", "info", "cta"].map((r) => <option key={r}>{r}</option>)}
          </select>
        : <label key={k} className="field"><span>{LABELS[k] || k}</span><Editor value={v} path={k} onChange={(nv) => onChange({ ...value, [k]: nv })} /></label>)}
    </div>
  );
}

// ------------------------------------------------------------------ 템플릿 (PNG로 그대로 저장되는 화면)
function SectionTitle({ en, ko }) {
  return <div className="d-title"><span>{en}</span><h2>{ko}</h2></div>;
}

// 상세페이지는 섹션을 "장" 단위로 나눈다. 생성 때 고른 장수(data.pages)에 맞춰
// 모자라면 사진·키워드·가격·안내 장을 덧붙이고, 많으면 내용을 버리지 않고 이웃 장끼리 합친다.
function fitPages(base, extras, n) {
  let ps = base.filter(Boolean).map((x) => (Array.isArray(x) ? x.filter(Boolean) : [x]));
  if (!n || ps.length === 0) return ps;
  const last = ps.length - 1;
  const add = extras.slice(0, Math.max(0, n - ps.length)).map((e) => [e]);
  ps = [...ps.slice(0, last), ...add, ps[last]];
  if (ps.length > n) {
    const per = ps.length / n;
    ps = Array.from({ length: n }, (_, i) => ps.slice(Math.round(i * per), Math.round((i + 1) * per)).flat());
  }
  return ps;
}

// 덧붙이는 장: 입력값(사진·키워드·가격)을 다시 보여 주거나 상품 사실이 없는 안내 문구만 쓴다
function extraItems(data, product) {
  const items = product.images.map((src) => ({ kind: "gallery", src }));
  if ((data.keywords || []).length) items.push({ kind: "summary", en: "KEYWORD", title: "한눈에 보기", items: data.keywords });
  if (product.price != null) items.push({ kind: "price" });
  items.push(
    { kind: "msg", en: "SAVE", title: "찜해 두고 다시 보세요", body: "필요할 때 바로 꺼내 볼 수 있어요" },
    { kind: "msg", en: "Q&A", title: "궁금한 점이 있으신가요?", body: "상품 문의로 남겨 주시면 답변드릴게요" },
    { kind: "msg", en: "SHARE", title: "필요한 분께 공유해 주세요", body: product.name },
    { kind: "msg", en: "REVIEW", title: "사용해 보시고 후기를 남겨 주세요", body: "다른 고객에게 큰 도움이 됩니다" },
  );
  return items;
}

function PageStack({ nodeRef, className, style, pages }) {
  return (
    <div ref={nodeRef} className={className} style={style}>
      {pages.map((p, i) => <div key={i} className="pg" data-pg={`${i + 1} / ${pages.length}`}>{p}</div>)}
    </div>
  );
}

function DetailTemplate({ data, product, theme, nodeRef }) {
  const imgs = product.images;
  const keywords = data.keywords || [];
  const recommend = data.recommend || [];
  const price = product.price != null ? `${product.price.toLocaleString()}원` : "";
  const pointImgs = imgs.slice(1); // 대표 사진은 첫 화면, 나머지는 포인트에 차례로
  const base = [
    <section key="hero" className="d-hero">
      {imgs[0] ? <img className="d-hero-img" src={imgs[0]} alt="" /> : <div className="d-hero-blank"><span>{product.name}</span></div>}
      <div className="d-hero-text">
        {product.category && <span className="d-pill">{product.category}</span>}
        <h1>{data.headline}</h1>
        {data.subheadline && <p className="d-sub">{data.subheadline}</p>}
        {keywords.length > 0 && <div className="d-chips">{keywords.map((k, i) => <span key={i}># {k}</span>)}</div>}
        {price && <p className="d-price"><small>판매가</small>{price}</p>}
      </div>
    </section>,
    data.points.length > 1 && (
      <section key="glance" className="d-glance">
        <SectionTitle en="CHECK POINT" ko="한눈에 보기" />
        <div className="d-glance-grid">
          {data.points.map((p, i) => <div key={i}><b>{String(i + 1).padStart(2, "0")}</b><span>{p.title}</span></div>)}
        </div>
      </section>
    ),
    ...data.points.map((p, i) => (
      <section key={`pt${i}`} className={`d-point ${i % 2 ? "alt" : ""}`}>
        <p className="d-point-no">POINT {String(i + 1).padStart(2, "0")}</p>
        <h3>{p.title}</h3>
        {p.body && <p className="d-point-body">{p.body}</p>}
        {pointImgs.length > 0 && <img src={pointImgs[i % pointImgs.length]} alt="" />}
      </section>
    )),
    data.story && <section key="story" className="d-story"><span className="d-quote">“</span><p>{data.story}</p></section>,
    recommend.length > 0 && (
      <section key="reco" className="d-reco">
        <SectionTitle en="RECOMMEND" ko="이런 분께 추천해요" />
        <ul>{recommend.map((r, i) => <li key={i}>{r}</li>)}</ul>
      </section>
    ),
    data.specs.length > 0 && (
      <section key="specs" className="d-specs">
        <SectionTitle en="INFORMATION" ko="상품 정보" />
        <table><tbody>{data.specs.map((s, i) => <tr key={i}><th>{s.label}</th><td>{s.value}</td></tr>)}</tbody></table>
      </section>
    ),
    data.usage_care.length > 0 && (
      <section key="care" className="d-care">
        <SectionTitle en="HOW TO CARE" ko="사용·관리 방법" />
        <ol>{data.usage_care.map((s, i) => <li key={i}><b>{i + 1}</b><span>{s}</span></li>)}</ol>
      </section>
    ),
    data.faq.length > 0 && (
      <section key="faq" className="d-faq">
        <SectionTitle en="FAQ" ko="자주 묻는 질문" />
        {data.faq.map((f, i) => <div key={i} className="d-qa"><p className="q"><b>Q</b>{f.q}</p><p className="a"><b>A</b>{f.a}</p></div>)}
      </section>
    ),
    [
      data.notice.length > 0 && (
        <section key="notice" className="d-notice">
          <h4>구매 전 꼭 확인해 주세요</h4>
          <ul>{data.notice.map((s, i) => <li key={i}>{s}</li>)}</ul>
        </section>
      ),
      <footer key="foot" className="d-foot"><span>{product.name}</span>{price && <b>{price}</b>}</footer>,
    ],
  ];
  const extras = extraItems(data, product).map((e, i) => {
    const k = `x${i}`;
    if (e.kind === "gallery") return <section key={k} className="d-x-gallery"><img src={e.src} alt="" /></section>;
    if (e.kind === "summary") return (
      <section key={k} className="d-x-msg"><SectionTitle en={e.en} ko={e.title} /><div className="d-chips">{e.items.map((t, j) => <span key={j}># {t}</span>)}</div></section>
    );
    if (e.kind === "price") return <section key={k} className="d-x-msg dark"><SectionTitle en="PRICE" ko={product.name} /><p className="d-x-price">{price}</p></section>;
    return <section key={k} className="d-x-msg"><span className="d-pill">{e.en}</span><h2 className="d-x-title">{e.title}</h2><p className="d-sub">{e.body}</p></section>;
  });
  return <PageStack nodeRef={nodeRef} className="tpl-detail" style={THEMES[theme]} pages={fitPages(base, extras, data.pages)} />;
}

// 매거진형 상세페이지: 쇼핑몰 앱 메인처럼 큰 사진 + 카피, 탭, 얇은 선·여백 위주의 에디토리얼 구성
function MagTitle({ en, ko }) {
  return <div className="m-title"><h2>{en}</h2>{ko && <p>{ko}</p>}</div>;
}

function MagazineTemplate({ data, product, theme, nodeRef }) {
  const imgs = product.images;
  const keywords = data.keywords || [];
  const recommend = data.recommend || [];
  const price = product.price != null ? `${product.price.toLocaleString()}원` : "";
  const pointImgs = imgs.length > 1 ? imgs.slice(1) : [];
  const storyImg = pointImgs.length ? pointImgs[pointImgs.length - 1] : imgs[0];
  const no = (i) => String(i + 1).padStart(2, "0");
  const base = [
    [
      <section key="hero" className={`m-hero ${imgs[0] ? "has-img" : "no-img"}`}>
        {imgs[0] && <img src={imgs[0]} alt="" />}
        <div className="m-hero-text">
          {product.category && <span className="m-cat">{product.category}</span>}
          <h1>{data.headline}</h1>
          {data.subheadline && <p>{data.subheadline}</p>}
          <i className="m-bar"><b /></i>
        </div>
      </section>,
      keywords.length > 0 && <nav key="tabs" className="m-tabs">{keywords.map((k, i) => <span key={i} className={i === 0 ? "on" : ""}>{k}</span>)}</nav>,
    ],
    (data.story || data.points[0]) && (
      <section key="edit" className="m-edit">
        {storyImg && <img src={storyImg} alt="" />}
        <div className="m-edit-text">
          <i className="m-line" />
          <h2>{data.story ? data.subheadline || product.name : data.points[0].title}</h2>
          <p>{data.story || data.points[0].body}</p>
        </div>
      </section>
    ),
    // 포인트는 한 장에 하나씩 (첫 장에만 섹션 제목)
    ...data.points.map((p, i) => (
      <section key={`pt${i}`} className={`m-points ${i ? "cont" : ""}`}>
        {i === 0 && <MagTitle en="POINT" ko="이 상품을 고른 이유" />}
        <article className={`m-point ${pointImgs.length ? "" : "text-only"}`}>
          {pointImgs.length > 0 && <img src={pointImgs[i % pointImgs.length]} alt="" />}
          <div>
            <span className="m-no">{no(i)}</span>
            <h3>{p.title}</h3>
            {p.body && <p>{p.body}</p>}
          </div>
        </article>
      </section>
    )),
    recommend.length > 0 && (
      <section key="reco" className="m-list-sec">
        <MagTitle en="FOR YOU" ko="이런 분께 추천해요" />
        <ul className="m-rows">{recommend.map((r, i) => <li key={i}><b>{no(i)}</b><span>{r}</span><em>♡</em></li>)}</ul>
      </section>
    ),
    data.specs.length > 0 && (
      <section key="specs" className="m-list-sec gray">
        <MagTitle en="INFORMATION" ko="상품 정보" />
        <dl className="m-specs">{data.specs.map((s, i) => <div key={i}><dt>{s.label}</dt><dd>{s.value}</dd></div>)}</dl>
      </section>
    ),
    data.usage_care.length > 0 && (
      <section key="care" className="m-list-sec">
        <MagTitle en="HOW TO CARE" ko="사용·관리 방법" />
        <ul className="m-rows">{data.usage_care.map((s, i) => <li key={i}><b>{no(i)}</b><span>{s}</span></li>)}</ul>
      </section>
    ),
    data.faq.length > 0 && (
      <section key="faq" className="m-list-sec">
        <MagTitle en="Q&A" ko="자주 묻는 질문" />
        <div className="m-faq">{data.faq.map((f, i) => <div key={i}><p className="q">Q. {f.q}</p><p className="a">{f.a}</p></div>)}</div>
      </section>
    ),
    [
      data.notice.length > 0 && (
        <section key="notice" className="m-notice">
          <h4>구매 전 확인해 주세요</h4>
          <ul>{data.notice.map((s, i) => <li key={i}>{s}</li>)}</ul>
        </section>
      ),
      <footer key="foot" className="m-foot">
        {imgs[0] ? <img src={imgs[0]} alt="" /> : <span className="m-ph" />}
        <div><small>{product.category || "PRODUCT"}</small><b>{product.name}</b>{price && <strong>{price}</strong>}</div>
        <em>♡</em>
      </footer>,
    ],
  ];
  const extras = extraItems(data, product).map((e, i) => {
    const k = `x${i}`;
    if (e.kind === "gallery") return <section key={k} className="m-x-gallery"><img src={e.src} alt="" /></section>;
    if (e.kind === "summary") return (
      <section key={k} className="m-x"><MagTitle en={e.en} ko={e.title} /><nav className="m-tabs center">{e.items.map((t, j) => <span key={j}>{t}</span>)}</nav></section>
    );
    if (e.kind === "price") return <section key={k} className="m-x gray"><MagTitle en="PRICE" ko={product.name} /><p className="m-x-price">{price}</p></section>;
    return <section key={k} className="m-x"><span className="m-x-en">{e.en}</span><i className="m-x-line" /><h2>{e.title}</h2><p>{e.body}</p></section>;
  });
  return <PageStack nodeRef={nodeRef} className="tpl-mag" style={THEMES[theme]} pages={fitPages(base, extras, data.pages)} />;
}

export const LAYOUTS = { 매거진: MagazineTemplate, 기본: DetailTemplate };
// 모바일 폭(390px) 레이아웃은 PNG를 3배(1170px)로 저장해 선명하게 한다
const MOBILE_LAYOUTS = new Set(["매거진"]);

// 색 테마: 템플릿 루트에 CSS 변수로 넣는다 (PNG에도 그대로 반영)
export const THEMES = {
  틸: { "--ac": "#0f766e", "--ac-soft": "#e3f2ef", "--ac-deep": "#0b3a36", "--ac-pop": "#5eead4" },
  코랄: { "--ac": "#d9503a", "--ac-soft": "#fcebe6", "--ac-deep": "#4a1d14", "--ac-pop": "#ffb4a3" },
  네이비: { "--ac": "#1d3a8a", "--ac-soft": "#e7ecfa", "--ac-deep": "#0e1b3d", "--ac-pop": "#93b4ff" },
  베이지: { "--ac": "#9a6a2f", "--ac-soft": "#f5eee2", "--ac-deep": "#3a2813", "--ac-pop": "#f2cf96" },
  모노: { "--ac": "#1f2328", "--ac-soft": "#f0f0ee", "--ac-deep": "#111111", "--ac-pop": "#d4d4d4" },
};

function CardTemplate({ card, index, total, product, theme, nodeRef }) {
  const { role } = card;
  const bullets = card.bullets || [];
  const label = card.label ?? "";
  // 표지는 대표 사진, 나머지 사진은 포인트 카드에 차례로 쓴다 (사진이 1장뿐이면 포인트 카드는 글자 디자인)
  const others = product.images.slice(1);
  const pointNo = role === "point" ? index : 0;
  const img = role === "cover" ? product.images[0] : role === "point" && others.length ? others[(pointNo - 1) % others.length] : null;
  const price = product.price != null ? `${product.price.toLocaleString()}원` : "";
  const dots = (
    <div className="c-dots">{Array.from({ length: total }, (_, i) => <i key={i} className={i === index ? "on" : ""} />)}</div>
  );

  if (role === "cover") {
    return (
      <div ref={nodeRef} className={`tpl-card c-cover ${img ? "has-img" : "no-img"}`} style={THEMES[theme]}>
        {img && <img className="c-bg-blur" src={img} alt="" />}
        {img && <img className="c-bg" src={img} alt="" />}
        <div className="c-shade" />
        {label && <span className="c-pill">{label}</span>}
        <div className="c-cover-text">
          <h2>{card.title}</h2>
          {card.body && <p className="c-body">{card.body}</p>}
          <p className="c-swipe">넘겨서 자세히 보기 →</p>
        </div>
        {dots}
      </div>
    );
  }
  if (role === "cta") {
    return (
      <div ref={nodeRef} className="tpl-card c-cta" style={THEMES[theme]}>
        {product.images[0] && <img className="c-cta-img" src={product.images[0]} alt="" />}
        <div className="c-cta-text">
          {label && <span className="c-pill light">{label}</span>}
          <h2>{card.title}</h2>
          {card.body && <p className="c-body">{card.body}</p>}
          {price && <p className="c-price">{price}</p>}
        </div>
        {dots}
      </div>
    );
  }
  return (
    <div ref={nodeRef} className={`tpl-card c-${role} ${img ? "has-img" : "no-img"}`} style={THEMES[theme]}>
      {img ? <div className="c-photo"><img src={img} alt="" /></div> : <span className="c-big">{String(index).padStart(2, "0")}</span>}
      <div className="c-text">
        <span className="c-pill">{label || (role === "point" ? "POINT" : "INFO")}</span>
        <h2>{card.title}</h2>
        {card.body && <p className="c-body">{card.body}</p>}
        {bullets.length > 0 && <ul className="c-list">{bullets.map((b, i) => <li key={i}>{b}</li>)}</ul>}
      </div>
      <p className="c-brand">{product.name}</p>
      {dots}
    </div>
  );
}

// ------------------------------------------------------------------ 결과 보기
function ContentView({ content, product, onSaved, onDeleted }) {
  const [data, setData] = useState(content.data);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [theme, setTheme] = useState(() => { try { return localStorage.getItem("theme") in THEMES ? localStorage.getItem("theme") : "틸"; } catch { return "틸"; } });
  const pickTheme = (t) => { setTheme(t); try { localStorage.setItem("theme", t); } catch { /* 무시 */ } };
  const [layout, setLayout] = useState(() => { try { return localStorage.getItem("detailLayout") in LAYOUTS ? localStorage.getItem("detailLayout") : "매거진"; } catch { return "매거진"; } });
  const pickLayout = (l) => { setLayout(l); try { localStorage.setItem("detailLayout", l); } catch { /* 무시 */ } };
  const Detail = LAYOUTS[layout];
  const mobile = MOBILE_LAYOUTS.has(layout);
  const detailRef = useRef(null);
  const cardRefs = useRef([]);
  useEffect(() => { setData(content.data); setEditing(false); setErr(""); }, [content]);

  const save = async () => {
    setBusy(true); setErr("");
    try { await api(`/contents/${content.id}`, { method: "PUT", body: JSON.stringify({ data }) }); onSaved(); setEditing(false); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const download = async () => {
    setBusy(true); setErr("");
    try {
      const base = product.name.replace(/[\\/:*?"<>|\s]+/g, "_");
      if (content.kind === "detail") {
        const pages = [...detailRef.current.querySelectorAll(":scope > .pg")];
        for (let i = 0; i < pages.length; i++) await downloadPng(pages[i], `${base}_상세${String(i + 1).padStart(2, "0")}.png`, mobile ? 3 : 1);
      }
      else for (let i = 0; i < data.cards.length; i++) await downloadPng(cardRefs.current[i], `${base}_카드${i + 1}.png`);
    } catch (e) { setErr("PNG 변환 실패: " + e.message); } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!window.confirm(`${KIND[content.kind]} #${content.id}을(를) 삭제할까요? 되돌릴 수 없습니다.`)) return;
    setBusy(true); setErr("");
    try { await api(`/contents/${content.id}`, { method: "DELETE" }); onDeleted(); }
    catch (e) { setErr("삭제 실패: " + e.message); setBusy(false); }
  };
  const downloadLong = async () => {
    setBusy(true); setErr("");
    try { await downloadPng(detailRef.current, `${product.name.replace(/[\\/:*?"<>|\s]+/g, "_")}_상세페이지_통이미지.png`, mobile ? 3 : 1); }
    catch (e) { setErr("PNG 변환 실패: " + e.message); } finally { setBusy(false); }
  };
  const editable = Object.fromEntries(Object.entries(data).filter(([k]) => k !== "missing_info" && k !== "pages"));

  return (
    <div className="panel">
      <div className="row between">
        <h3>{KIND[content.kind]} <small className="muted">#{content.id} · {content.tone} · {content.analyzer}</small></h3>
        <div className="row">
          {content.kind === "detail" && (
            <select value={layout} onChange={(e) => pickLayout(e.target.value)} title="레이아웃">
              {Object.keys(LAYOUTS).map((l) => <option key={l} value={l}>레이아웃: {l}{MOBILE_LAYOUTS.has(l) ? " (모바일)" : " (PC 860)"}</option>)}
            </select>
          )}
          <select value={theme} onChange={(e) => pickTheme(e.target.value)} title="색 테마">
            {Object.keys(THEMES).map((t) => <option key={t} value={t}>테마: {t}</option>)}
          </select>
          <button className="ghost" onClick={() => (editing ? (setData(content.data), setEditing(false)) : setEditing(true))}>{editing ? "취소" : "문구 수정"}</button>
          {editing && <button onClick={save} disabled={busy}>저장</button>}
          <button onClick={download} disabled={busy || editing}>{content.kind === "detail" ? "PNG 다운로드 (장별)" : "PNG 다운로드"}</button>
          {content.kind === "detail" && <button className="ghost" onClick={downloadLong} disabled={busy || editing}>통이미지</button>}
          <button className="ghost danger" onClick={remove} disabled={busy || editing}>삭제</button>
        </div>
      </div>
      {content.analyzer !== "claude-haiku-5-5" && <p className="warn-box">AI 생성이 불가해 입력값으로 채운 기본 문구입니다 ({content.analyzer}).</p>}
      {content.warnings.length > 0 && (
        <div className="warn-box">
          <b>확인이 필요한 표현</b>
          <ul>{content.warnings.map((w, i) => (
            <li key={i}>{w.type === "banned" ? `과장·금지 표현 "${w.text}"` : `입력에 없는 숫자 "${w.text}"`} — <span className="muted">{w.where}</span></li>
          ))}</ul>
        </div>
      )}
      {data.missing_info?.length > 0 && <p className="muted small">입력에 없어서 비워 둔 정보: {data.missing_info.join(", ")}</p>}
      {err && <div className="error">{err}</div>}
      {editing && (
        <div className="editor">
          {Object.entries(editable).map(([k, v]) => (
            <label key={k} className="field block"><span>{LABELS[k] || k}</span>
              <Editor value={v} path={k} onChange={(nv) => setData({ ...data, [k]: nv })} /></label>
          ))}
        </div>
      )}
      {/* PNG는 화면 밖의 원본 크기 복사본에서 만든다 (미리보기는 축소 표시) */}
      <div className="export-stage" aria-hidden="true">
        {content.kind === "detail"
          ? <Detail data={data} product={product} theme={theme} nodeRef={detailRef} />
          : data.cards.map((c, i) => (
              <CardTemplate key={i} card={c} index={i} total={data.cards.length} product={product} theme={theme} nodeRef={(el) => (cardRefs.current[i] = el)} />
            ))}
      </div>
      {content.kind === "detail" ? (
        <div className={`preview detail-scale ${mobile ? "mobile" : ""}`}><div className="zoom"><Detail data={data} product={product} theme={theme} /></div></div>
      ) : (
        <>
          <div className="preview cards">
            {data.cards.map((c, i) => (
              <div key={i} className="card-scale">
                <div className="zoom"><CardTemplate card={c} index={i} total={data.cards.length} product={product} theme={theme} /></div>
              </div>
            ))}
          </div>
          <h4>캡션</h4>
          <p className="reply">{data.caption}{"\n\n"}{data.hashtags.map((h) => `#${h}`).join(" ")}</p>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ 탭 전체
export default function ContentStudio() {
  const [products, setProducts] = useState([]);
  const [selId, setSelId] = useState(null);
  const [product, setProduct] = useState(null);
  const [contentId, setContentId] = useState(null);
  const [opt, setOpt] = useState({ tone: "기본", cards: 6 });
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");

  const load = useCallback(async (id = selId) => {
    try {
      setProducts(await api("/products"));
      setProduct(id ? await api(`/products/${id}`) : null);
      setErr("");
    } catch (e) { setErr("백엔드(localhost:8000)에 연결할 수 없습니다. " + e.message); }
  }, [selId]);
  useEffect(() => { load(); }, [load]);

  const generate = async (kind) => {
    setBusy(kind); setErr("");
    try {
      const c = await api(`/products/${product.id}/${kind === "detail" ? "detail-page" : "card-news"}`, { method: "POST", body: JSON.stringify(opt) });
      await load(product.id);
      setContentId(c.id);
    } catch (e) { setErr(e.message); } finally { setBusy(""); }
  };
  const content = product?.contents?.find((c) => c.id === contentId) || product?.contents?.[0];

  return (
    <div className="grid studio">
      <section>
        {err && <div className="error">{err}</div>}
        {product ? (
          <>
            <div className="panel row between wrap">
              <b>{product.name}</b>
              <div className="row wrap">
                <select value={opt.tone} onChange={(e) => setOpt({ ...opt, tone: e.target.value })}>{TONES.map((t) => <option key={t}>{t}</option>)}</select>
                <select value={opt.cards} onChange={(e) => setOpt({ ...opt, cards: Number(e.target.value) })}>
                  {[3, 4, 5, 6, 7, 8, 9, 10].map((n) => <option key={n} value={n}>카드 {n}장</option>)}
                </select>
                <button onClick={() => generate("detail")} disabled={!!busy}>{busy === "detail" ? "생성 중…" : "상세페이지 생성"}</button>
                <button onClick={() => generate("cardnews")} disabled={!!busy}>{busy === "cardnews" ? "생성 중…" : `카드뉴스 생성 (${opt.cards}장)`}</button>
              </div>
            </div>
            {product.contents.length > 0 && (
              <div className="row wrap history">
                {product.contents.map((c) => (
                  <button key={c.id} className={c.id === content?.id ? "" : "ghost"} onClick={() => setContentId(c.id)}>
                    {KIND[c.kind]} #{c.id}{c.warnings.length ? ` ⚠${c.warnings.length}` : ""}
                  </button>
                ))}
              </div>
            )}
            {content ? <ContentView key={content.id} content={content} product={product} onSaved={() => load(product.id)}
                onDeleted={() => { setContentId(null); load(product.id); }} />
              : <div className="panel muted">상세페이지나 카드뉴스를 생성하면 여기에 미리보기가 나옵니다.</div>}
          </>
        ) : <div className="panel muted">오른쪽에서 상품을 등록하거나 목록에서 선택하세요.</div>}
      </section>
      <aside>
        <div className="panel">
          <div className="row between"><h3>상품</h3><button className="ghost" onClick={() => { setSelId(null); setContentId(null); }}>+ 새 상품</button></div>
          <ul className="plist">
            {products.map((p) => (
              <li key={p.id} className={p.id === selId ? "sel" : ""} onClick={() => { setSelId(p.id); setContentId(null); }}>
                {p.images[0] ? <img src={p.images[0]} alt="" /> : <span className="noimg" />}
                <span>{p.name}</span>
              </li>
            ))}
            {!products.length && <li className="muted">등록된 상품이 없습니다.</li>}
          </ul>
        </div>
        <ProductForm product={product} onSaved={(id) => { setSelId(id); load(id); }} />
      </aside>
    </div>
  );
}
