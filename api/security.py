from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from modules import access

PUBLIC = {"/", "/health", "/health/ready", "/voice/health", "/webhook", "/webhook/whatsapp", "/webhook/tolet24",
          "/manifest.webmanifest", "/sw.js", "/auth/login", "/auth/youtube/callback",
          "/pwa/icon-192.png", "/pwa/icon-512.png", "/pwa/apple-touch-icon.png",
          "/privacy", "/terms", "/data-deletion"}

def _render_login_html() -> str:
    needs_2fa = access.totp_enabled()
    otp_field = (
        '<label for="otp">Authenticator code</label>'
        '<input id="otp" required inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}">'
        if needs_2fa else ""
    )
    code_expr = "document.querySelector('#otp').value" if needs_2fa else "''"
    err_msg = (
        "Sign-in failed. Check the password and use a fresh code."
        if needs_2fa else "Sign-in failed. Check your admin password."
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Edge Assistant · Sign in</title>
<style>:root{{color-scheme:dark;accent-color:#6366F1}}*{{box-sizing:border-box;font-family:"Inter",system-ui,sans-serif}}
body{{background:radial-gradient(600px circle at 50% 0%,rgba(99,102,241,.22),#080B12 65%);color:#F8FAFC;min-height:100vh;display:grid;place-items:center;margin:0;padding:20px}}
.card{{width:100%;max-width:390px;background:rgba(15,20,32,.92);border:1px solid rgba(148,163,184,.2);border-radius:22px;padding:28px 26px;box-shadow:0 24px 60px rgba(0,0,0,.55)}}
h1{{font-size:1.35rem;margin:0 0 6px;display:flex;align-items:center;gap:10px}}
.sub{{color:#94A3B8;font-size:.86rem;margin:0 0 22px}}
label{{display:block;font-size:.84rem;color:#CBD5E1;margin-bottom:6px;font-weight:500}}
input,button{{display:block;width:100%;padding:12px 14px;border-radius:12px;font:inherit;min-height:44px}}
input{{background:#0B0F1A;color:#F8FAFC;border:1px solid rgba(148,163,184,.24);margin:0 0 16px}}
input:focus-visible,button:focus-visible{{outline:2px solid #818CF8;outline-offset:2px}}
button{{background:linear-gradient(135deg,#4F46E5,#6366F1);color:#fff;border:0;font-weight:600;cursor:pointer;margin-top:4px}}
button:hover{{filter:brightness(1.08)}}p#error{{color:#FDA4AF;font-size:.86rem;min-height:20px;margin:12px 0 0}}</style>
<main class="card"><h1><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#818CF8" stroke-width="2" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>Edge Assistant</h1>
<p class="sub">Sign in with your administrator credentials</p>
<form id="sign"><label for="pw">Admin password</label><input type="password" id="pw" required autocomplete="current-password">
{otp_field}
<button>Sign in</button></form><p id="error" role="alert"></p></main>
<script>document.querySelector('form').onsubmit=async e=>{{
e.preventDefault();
const r=await fetch('/auth/login',{{method:'POST',headers:{{'Content-Type':'application/json','X-Edge-UI':'1'}},
body:JSON.stringify({{password:document.querySelector('#pw').value,code:{code_expr}}})}});
if(r.ok)location.replace('/live');else document.querySelector('#error').textContent='{err_msg}';
}}</script></html>"""


class Credentials(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(default="", max_length=6)


def install(app: FastAPI):
    @app.get("/health/ready")
    def ready():
        from fastapi.responses import JSONResponse
        from modules.cloud_runtime import worker_health
        from config.settings import Settings
        ok = all(worker_health(Settings().db_path).values())
        return JSONResponse({"ready":ok}, status_code=200 if ok else 503,
                            headers={"Cache-Control":"no-store"})

    @app.get("/health/details")
    def details():
        from modules.operations import Ops
        return Ops().health()

    @app.post("/auth/login")
    def signin(data: Credentials, request: Request):
        if request.headers.get("content-type","").split(";")[0] != "application/json":
            raise HTTPException(415)
        token = access.login(data.password,data.code)
        if not token:
            raise HTTPException(401, "Invalid or expired credentials")
        browser = request.headers.get("x-edge-ui") == "1"
        result = JSONResponse({"expires_in":28800, **({} if browser else {"access_token":token,"token_type":"bearer"})},
                              headers={"Cache-Control":"no-store"})
        if browser:
            result.set_cookie("edge_session",token,httponly=True,secure=request.url.scheme=="https",
                              samesite="strict",max_age=28800)
        return result

    @app.post("/auth/logout")
    def logout(request: Request):
        access.revoke(request.state.token)
        result = RedirectResponse("/live",status_code=303)
        result.delete_cookie("edge_session")
        return result

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        path = request.url.path
        if path in PUBLIC or request.method == "OPTIONS":
            return await call_next(request)
        client_host = request.client.host if request.client else ""
        if access.local_request(client_host, request.headers):
            request.state.token = "local-dev"
            with access.admin_tasks(access.desktop()):
                result = await call_next(request)
            result.headers["Cache-Control"] = "private, no-store"
            result.headers["X-Content-Type-Options"] = "nosniff"
            return result
        header = request.headers.get("authorization","")
        bearer = header.startswith("Bearer ")
        token = header[7:] if bearer else request.cookies.get("edge_session","")
        if not bearer and request.method not in ("GET","HEAD") and request.headers.get("x-edge-ui") != "1":
            return JSONResponse({"detail":"Bearer token required"},401)
        scope = await run_in_threadpool(access.session_scope, token)
        valid = scope in ("admin","password_session")
        admin = valid
        if not valid and path.startswith("/media/output/"):
            valid = await run_in_threadpool(access.allowed, request.query_params.get("grant",""),
                                             "media:"+path[len("/media/output/"):])
        if not valid:
            if path == "/live":
                return HTMLResponse(_render_login_html(), headers={"Cache-Control":"no-store","X-Frame-Options":"DENY"})
            return JSONResponse({"detail":"Sign in required"},401,headers={"WWW-Authenticate":"Bearer"})
        request.state.token = token
        if admin:
            with access.admin_tasks(scope == "password_session"):
                result = await call_next(request)
        else:
            result = await call_next(request)
        result.headers["Cache-Control"] = "private, no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        return result
