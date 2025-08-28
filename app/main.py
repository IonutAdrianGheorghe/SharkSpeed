from contextlib import asynccontextmanager
from datetime import datetime, UTC
import io
import platform
import random
import socket
import string

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, AnyHttpUrl
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

import qrcode

from .models import Link
from .deps import get_session, init_db
from .settings import settings


# --- helpers ---------------------------------------------------------------

BASE62 = string.ascii_letters + string.digits


def gen_code(n: int = 7) -> str:
    """Generate a URL-safe short code."""
    return "".join(random.choice(BASE62) for _ in range(n))


def short_url(code: str) -> str:
    base = str(settings.BASE_URL).rstrip("/")
    return f"{base}/{code}"


# --- lifespan (startup/shutdown) -------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


# APP
app = FastAPI(title="SharkSpeed", version="1.1.0", lifespan=lifespan)


# --- Schemas ----------------------------------------------------------------

class CreateLinkIn(BaseModel):
    code: str
    target: AnyHttpUrl


class AutoCreateIn(BaseModel):
    target: AnyHttpUrl
    code_length: int = 7


class LinkOut(BaseModel):
    code: str
    target: AnyHttpUrl
    clicks: int


class StatsOut(BaseModel):
    total_links: int
    total_clicks: int


# --- Homepage ---------------------------------------------------------------

@app.get("/", include_in_schema=False, response_class=HTMLResponse)
async def homepage(request: Request):
    host = socket.gethostname()
    pyv = platform.python_version()
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S %Z")

    html = f"""
    <!doctype html>
    <html>
    <head>
      <meta charset="utf-8" />
      <title>SharkSpeed 🦈💨</title>
      <style>
        body {{ font-family: ui-sans-serif, system-ui, Arial; background:#0c1222; color:#e6eefc; }}
        .wrap {{ max-width: 780px; margin: 4rem auto; }}
        h1 {{ font-size: 2.2rem; margin-bottom: .5rem; }}
        .muted {{ color:#9db2d4; }}
        .card {{ background:#121a2c; border:1px solid #1c2741; padding:1.2rem; border-radius:12px; margin-top:1rem; }}
        input[type=text] {{ width: 70%; padding: .7rem; border-radius: 8px; border: 1px solid #223154; background:#0b1323; color:#e6eefc; }}
        button {{ padding:.7rem 1rem; border-radius:8px; border:0; background:#2ea043; color:white; cursor:pointer; }}
        a {{ color:#80c0ff; }}
        .grid {{ display:grid; grid-template-columns: 1fr 1fr; gap:1rem; }}
        .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
        .ok {{ color:#2ea043; }}
        .err {{ color:#ff6b6b; }}
        img.qr {{ margin-top: .8rem; background:white; padding:6px; border-radius:8px; }}
      </style>
    </head>
    <body>
      <div class="wrap">
        <h1>SharkSpeed 🦈💨</h1>
        <div class="muted">Ultra-snappy URL shortener • Python {pyv} • {host} • {now}</div>

        <div class="card">
          <h3>Create short link</h3>
          <div>
            <input id="url" type="text" placeholder="https://example.com/very/long/url" />
            <button onclick="makeShort()">Shorten</button>
          </div>
          <div id="result" class="mono" style="margin-top:.8rem"></div>
          <img id="qr" class="qr" style="display:none" />
        </div>

        <div class="grid">
          <div class="card">
            <h3>Docs</h3>
            <p><a href="/docs">Swagger UI</a> • <a href="/redoc">ReDoc</a></p>
          </div>
          <div class="card">
            <h3>Health</h3>
            <p class="mono"><a href="/health">/health</a></p>
          </div>
        </div>
      </div>

      <script>
        async function makeShort() {{
          const target = document.getElementById('url').value.trim();
          const r = await fetch('/shorten', {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ target }})
          }});
          const el = document.getElementById('result');
          const qr = document.getElementById('qr');
          if (r.ok) {{
            const data = await r.json();
            el.innerHTML = '<span class="ok">OK</span> ' + data.code + ' → ' +
                           '<a href="' + data.short_url + '" target="_blank">' + data.short_url + '</a>';
            qr.src = '/links/' + data.code + '/qr';
            qr.style.display = 'block';
          }} else {{
            const t = await r.text();
            el.innerHTML = '<span class="err">Error</span> ' + t;
            qr.style.display = 'none';
          }}
        }}
      </script>
    </body>
    </html>
    """
    return HTMLResponse(html)


# --- Core API ---------------------------------------------------------------

@app.post("/links", response_model=LinkOut, status_code=201)
async def create_link(payload: CreateLinkIn, session: AsyncSession = Depends(get_session)):
    """Create using a custom code (409 if code exists)."""
    exists = await session.exec(select(Link).where(Link.code == payload.code))
    if exists.first():
        raise HTTPException(status_code=409, detail="code already exists")
    link = Link(code=payload.code, target=str(payload.target))
    session.add(link)
    await session.commit()
    await session.refresh(link)
    return LinkOut(code=link.code, target=link.target, clicks=link.clicks)


@app.post("/shorten", status_code=201)
async def auto_shorten(payload: AutoCreateIn, session: AsyncSession = Depends(get_session)):
    """
    Create using an auto-generated code.
    Returns expanded payload including the final short URL.
    """
    # try a few times to find a free code
    for _ in range(8):
        code = gen_code(payload.code_length)
        exists = await session.exec(select(Link).where(Link.code == code))
        if not exists.first():
            break
    else:
        raise HTTPException(status_code=503, detail="could not allocate code")

    link = Link(code=code, target=str(payload.target))
    session.add(link)
    await session.commit()
    await session.refresh(link)
    return {
        "code": link.code,
        "target": link.target,
        "clicks": link.clicks,
        "short_url": short_url(link.code),
        "qr_url": f"/links/{link.code}/qr",
    }


@app.get("/{code}")
async def resolve(code: str, session: AsyncSession = Depends(get_session)):
    """Resolve and redirect (307). Increments click counter."""
    res = await session.exec(select(Link).where(Link.code == code))
    link = res.first()
    if not link:
        raise HTTPException(status_code=404, detail="not found")
    link.clicks += 1
    link.last_access_at = datetime.now(UTC)
    session.add(link)
    await session.commit()
    return RedirectResponse(url=link.target, status_code=307)


@app.get("/links/{code}", response_model=LinkOut)
async def info(code: str, session: AsyncSession = Depends(get_session)):
    """Return link metadata (code, target, clicks)."""
    res = await session.exec(select(Link).where(Link.code == code))
    link = res.first()
    if not link:
        raise HTTPException(status_code=404, detail="not found")
    return LinkOut(code=link.code, target=link.target, clicks=link.clicks)


@app.get("/links/{code}/qr")
async def qr_png(code: str, session: AsyncSession = Depends(get_session)):
    """Return QR code PNG for the short URL."""
    res = await session.exec(select(Link).where(Link.code == code))
    link = res.first()
    if not link:
        raise HTTPException(status_code=404, detail="not found")
    url = short_url(link.code)
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


@app.get("/stats", response_model=StatsOut)
async def stats(session: AsyncSession = Depends(get_session)):
    """Global stats: number of links and total clicks."""
    result = await session.exec(select(func.count(Link.id), func.coalesce(func.sum(Link.clicks), 0)))
    total_links, total_clicks = result.one()
    return StatsOut(total_links=total_links, total_clicks=total_clicks)


@app.get("/health", response_class=JSONResponse)
async def health():
    return {
        "status": "ok",
        "app": "SharkSpeed",
        "version": "1.1.0",
        "timestamp": datetime.now(UTC).isoformat(),
    }
