import { useRef, useState } from "react";

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export default function Login({ onLogin }) {
  const [form, setForm] = useState({ email: "", password: "", remember: true });
  const [errors, setErrors] = useState({});
  const [alert, setAlert] = useState("");
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState(false);
  const emailRef = useRef(null);
  const pwRef = useRef(null);

  const set = (k, v) => { setForm({ ...form, [k]: v }); setErrors({ ...errors, [k]: "" }); setAlert(""); };

  const submit = async (e) => {
    e.preventDefault();
    const errs = {};
    if (!form.email.trim()) errs.email = "이메일을 입력해 주세요.";
    else if (!EMAIL_RE.test(form.email.trim())) errs.email = "이메일 형식을 확인해 주세요.";
    if (!form.password) errs.password = "비밀번호를 입력해 주세요.";
    setErrors(errs);
    if (errs.email) return emailRef.current?.focus();
    if (errs.password) return pwRef.current?.focus();

    setBusy(true);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...form, email: form.email.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) return onLogin(data);
      const detail = typeof data.detail === "string" ? data.detail : "로그인하지 못했습니다. 입력값을 확인해 주세요.";
      setAlert(detail);
      pwRef.current?.select();
    } catch {
      setAlert("서버에 연결할 수 없습니다. 백엔드가 켜져 있는지 확인해 주세요.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login">
      <section className="brand" aria-hidden="true">
        <div className="logo"><i />커머스 운영</div>
        <h1>문의와 주문을 한곳에서,<br />Agent가 함께 처리합니다</h1>
        <p>우선순위대로 문의를 확인하고, 주문·이용정책을 근거로<br />처리안과 고객 답변 초안을 바로 만들어 보세요.</p>
        <div className="preview"><div className="bar" /><div className="menu" /><div className="pwork" /><div className="pchat" /></div>
        <div className="copy">© 커머스 운영</div>
      </section>

      <section className="form-side">
        <form className="login-card" onSubmit={submit} noValidate>
          <h2>상담원 로그인</h2>
          <p className="sub">계정 정보를 입력해 주세요.</p>

          {alert && <div className="alert" role="alert">{alert}</div>}

          <div className={`field ${errors.email ? "invalid" : ""}`}>
            <label htmlFor="email">이메일</label>
            <input id="email" ref={emailRef} type="email" placeholder="name@example.com" autoComplete="username"
              autoFocus value={form.email} onChange={(e) => set("email", e.target.value)} aria-invalid={!!errors.email} />
            {errors.email && <div className="hint">{errors.email}</div>}
          </div>

          <div className={`field ${errors.password ? "invalid" : ""}`}>
            <label htmlFor="password">비밀번호</label>
            <div className="pw">
              <input id="password" ref={pwRef} type={show ? "text" : "password"} placeholder="비밀번호를 입력하세요"
                autoComplete="current-password" value={form.password}
                onChange={(e) => set("password", e.target.value)} aria-invalid={!!errors.password} />
              <button type="button" className="toggle" onClick={() => { setShow(!show); pwRef.current?.focus(); }}
                aria-label={show ? "비밀번호 숨기기" : "비밀번호 보기"} aria-pressed={show}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" />
                  {show && <line x1="3" y1="3" x2="21" y2="21" />}
                </svg>
              </button>
            </div>
            {errors.password && <div className="hint">{errors.password}</div>}
          </div>

          <label className="check remember">
            <input type="checkbox" checked={form.remember} onChange={(e) => set("remember", e.target.checked)} />
            로그인 상태 유지 (30일)
          </label>

          <button className="primary" disabled={busy}>
            {busy && <span className="spinner" aria-hidden="true" />}{busy ? "로그인 중…" : "로그인"}
          </button>
          <p className="muted note">계정은 관리자가 만들어 드립니다.</p>
        </form>
      </section>
    </div>
  );
}
