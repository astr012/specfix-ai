"""Dedicated FastAPI sample authentication app for deterministic Playwright testing."""

from html import escape
import re
import secrets
import socket
import threading
import time
from typing import Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
import uvicorn

# Deterministic test accounts for automated E2E verification.
TEST_USERS: dict[str, dict[str, str]] = {
    "alice@specfix.dev": {
        "password": "SpecFix@2026",
        "display_name": "Alice",
        "role": "QA Lead",
    },
    "admin@specfix.dev": {
        "password": "Admin@2026",
        "display_name": "Admin",
        "role": "Administrator",
    },
}

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_COOKIE = "specfix_sample_session"

app = FastAPI(title="SpecFix Sample Auth App")
_SESSIONS: dict[str, str] = {}


def _render_login_html(
    error_message: str = "",
    info_message: str = "",
    email_value: str = "",
) -> str:
    error_block = (
        f'<div id="error-message" role="alert" class="msg error">{escape(error_message)}</div>'
        if error_message
        else ""
    )
    info_block = (
        f'<div id="info-message" role="status" class="msg info">{escape(info_message)}</div>'
        if info_message
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>SpecFix Sample Auth - Login</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: #F5F5F7;
      color: #1D1D1F;
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 100vh;
      margin: 0;
    }}
    .card {{
      background: #FFFFFF;
      border: 1px solid #E5E5EA;
      border-radius: 14px;
      padding: 2rem;
      width: 360px;
      box-shadow: 0 1px 4px rgba(0, 0, 0, 0.04);
    }}
    h1 {{ font-size: 1.35rem; margin: 0 0 0.35rem 0; }}
    .sub {{ color: #86868B; font-size: 0.86rem; margin-bottom: 1.25rem; }}
    label {{ display: block; font-size: 0.82rem; font-weight: 500; margin-bottom: 0.3rem; }}
    input {{
      width: 100%;
      box-sizing: border-box;
      padding: 0.55rem 0.7rem;
      border: 1px solid #E5E5EA;
      border-radius: 8px;
      margin-bottom: 0.9rem;
      font-size: 0.92rem;
    }}
    button {{
      width: 100%;
      padding: 0.62rem;
      background: #6B9B80;
      color: #FFFFFF;
      border: none;
      border-radius: 8px;
      font-weight: 600;
      cursor: pointer;
    }}
    .msg {{
      padding: 0.6rem 0.75rem;
      border-radius: 8px;
      font-size: 0.84rem;
      margin-bottom: 1rem;
    }}
    .error {{ background: #FDECEC; color: #9E2A2B; border: 1px solid #F5C2C2; }}
    .info {{ background: #EEF4F0; color: #1D1D1F; border: 1px solid #6B9B80; }}
  </style>
</head>
<body>
  <main class="card">
    <h1 id="login-heading">Sign in to SpecFix Demo</h1>
    <p class="sub">Sample authentication target for E2E verification</p>
    {error_block}
    {info_block}
    <form method="post" action="/login" novalidate>
      <label for="email">Email</label>
      <input id="email" name="email" type="email" value="{escape(email_value)}" placeholder="alice@specfix.dev" />
      <label for="password">Password</label>
      <input id="password" name="password" type="password" placeholder="Enter password" />
      <button id="login-button" type="submit">Sign In</button>
    </form>
  </main>
</body>
</html>"""


def _render_dashboard_html(email: str, display_name: str, role: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>SpecFix Sample Auth - Dashboard</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: #F5F5F7;
      color: #1D1D1F;
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 100vh;
      margin: 0;
    }}
    .card {{
      background: #FFFFFF;
      border: 1px solid #E5E5EA;
      border-radius: 14px;
      padding: 2rem;
      width: 400px;
      box-shadow: 0 1px 4px rgba(0, 0, 0, 0.04);
    }}
    h1 {{ font-size: 1.35rem; margin: 0 0 0.5rem 0; }}
    .meta {{ color: #86868B; font-size: 0.9rem; margin-bottom: 1.5rem; }}
    button {{
      padding: 0.58rem 1.1rem;
      background: #6B9B80;
      color: #FFFFFF;
      border: none;
      border-radius: 8px;
      font-weight: 600;
      cursor: pointer;
    }}
  </style>
</head>
<body>
  <main class="card">
    <h1 id="welcome-heading">Welcome, {escape(display_name)}</h1>
    <p id="user-email" class="meta">Signed in as {escape(email)} ({escape(role)})</p>
    <form method="post" action="/logout">
      <button id="logout-button" type="submit">Log Out</button>
    </form>
  </main>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def root() -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=303)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, logged_out: int = 0) -> HTMLResponse:
    info = "You have been logged out." if logged_out == 1 else ""
    return HTMLResponse(content=_render_login_html(info_message=info))


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    email: str = Form(default=""),
    password: str = Form(default=""),
) -> Any:
    cleaned_email = email.strip().lower()
    if not cleaned_email:
        return HTMLResponse(
            content=_render_login_html(error_message="Email is required."),
            status_code=400,
        )
    if not EMAIL_PATTERN.match(cleaned_email):
        return HTMLResponse(
            content=_render_login_html(
                error_message="Enter a valid email address.",
                email_value=email.strip(),
            ),
            status_code=400,
        )
    if not password:
        return HTMLResponse(
            content=_render_login_html(
                error_message="Password is required.",
                email_value=cleaned_email,
            ),
            status_code=400,
        )
    if len(password) < 6:
        return HTMLResponse(
            content=_render_login_html(
                error_message="Password must be at least 6 characters.",
                email_value=cleaned_email,
            ),
            status_code=400,
        )

    user = TEST_USERS.get(cleaned_email)
    if not user or user["password"] != password:
        return HTMLResponse(
            content=_render_login_html(
                error_message="Invalid email or password.",
                email_value=cleaned_email,
            ),
            status_code=401,
        )

    token = secrets.token_urlsafe(16)
    _SESSIONS[token] = cleaned_email
    response = RedirectResponse(url="/dashboard", status_code=303)
    response.set_cookie(key=SESSION_COOKIE, value=token, httponly=True)
    return response


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request) -> Any:
    token = request.cookies.get(SESSION_COOKIE, "")
    email = _SESSIONS.get(token)
    if not email or email not in TEST_USERS:
        return RedirectResponse(url="/login", status_code=303)
    user = TEST_USERS[email]
    return HTMLResponse(
        content=_render_dashboard_html(
            email=email,
            display_name=user["display_name"],
            role=user["role"],
        ),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.post("/logout")
def logout(request: Request) -> RedirectResponse:
    token = request.cookies.get(SESSION_COOKIE, "")
    if token:
        _SESSIONS.pop(token, None)
    response = RedirectResponse(url="/login?logged_out=1", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class SampleAuthServer:
    """Context manager running the deterministic sample auth server on localhost."""

    def __init__(self, port: int | None = None) -> None:
        self.port = port or _find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "SampleAuthServer":
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=self.port,
            log_level="error",
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if self._server.started:
                break
            time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5.0)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8600, log_level="info")
