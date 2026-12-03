from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .asr import ASRService, ASRUnavailable
from .config import settings
from .memory import MemoryStore
from .orchestrator import CompanionOrchestrator
from .wake import is_end, is_wake, sanitize
from .schemas import HealthResponse, WakeCheckResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("taotao")

settings.ensure_dirs()
memory = MemoryStore(settings.db_path)
asr = ASRService(settings)
orchestrator = CompanionOrchestrator(settings, memory)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.ensure_dirs()
    logger.info("桃桃 backend ready: llm=%s tts=%s", settings.llm_configured, settings.tts_provider)
    yield


app = FastAPI(title="Taotao Companion Backend", version="1.0.0", lifespan=lifespan)
ASSETS = Path(__file__).resolve().parents[2] / "assets"
if ASSETS.is_dir():
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_device_token(request: Request) -> None:
    expected = settings.device_token
    if not expected:
        return
    auth = request.headers.get("authorization", "")
    if auth != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="invalid device token")


class TextChatBody(BaseModel):
    text: str
    device_id: str = "SDG02-DEV"


async def run_chat(device_id: str, text: str, wav: bytes | None = None):
    if not text.strip():
        raise HTTPException(status_code=422, detail="empty text")
    try:
        return await orchestrator.handle(device_id, text, wav)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("companion pipeline failed")
        raise HTTPException(status_code=502, detail=f"companion pipeline failed: {exc}") from exc


@app.get("/", response_class=HTMLResponse)
async def index():
    return PREVIEW_HTML


@app.get("/api/v1/health", response_model=HealthResponse)
async def health():
    return HealthResponse(
        ok=True,
        asr_provider=settings.asr_provider,
        llm_configured=orchestrator.llm.configured,
        llm_model=settings.llm_model,
        tts_provider=settings.tts_provider,
        tts_voice=orchestrator.tts.voice_label,
        ffmpeg_available=bool(shutil.which("ffmpeg") or shutil.which("afconvert")),
    )


@app.post("/api/v1/wake/check", response_model=WakeCheckResponse)
async def wake_check(request: Request, _: None = Depends(require_device_token)):
    """ASR-only endpoint for the always-on wake loop.

    The device records 5 s chunks and posts each one here.  No LLM / TTS is
    paid until the wake word is heard.
    """
    content_type = request.headers.get("content-type", "audio/wav").lower()
    body = await request.body()
    if not body:
        raise HTTPException(status_code=422, detail="empty request body")
    started = time.monotonic()
    try:
        profile = await asyncio.to_thread(memory.profile, request.headers.get("x-device-id", "SDG02-DEV"))
        text = await asr.transcribe(body, content_type, profile.nickname)
    except ASRUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("wake ASR failed: %s", exc)
        return WakeCheckResponse(text="", wake=False, end=False)
    text = sanitize(text)
    logger.info("WAKE ASR %.1fs: %s", time.monotonic() - started, text[:80])
    return WakeCheckResponse(text=text, wake=is_wake(text), end=is_end(text))


@app.post("/api/v1/text")
async def text_chat(body: TextChatBody, _: None = Depends(require_device_token)):
    return await run_chat(body.device_id, body.text)


@app.post("/api/v1/device/chat")
async def device_chat(request: Request, _: None = Depends(require_device_token)):
    device_id = request.headers.get("x-device-id", "SDG02-DEV")
    content_type = request.headers.get("content-type", "application/octet-stream").lower()
    body = await request.body()
    if not body:
        raise HTTPException(status_code=422, detail="empty request body")

    if "application/json" in content_type:
        try:
            payload = json.loads(body)
            text = str(payload.get("text", ""))
            device_id = str(payload.get("device_id", device_id))
        except Exception as exc:
            raise HTTPException(status_code=422, detail="invalid JSON") from exc
        return await run_chat(device_id, text)

    started = time.monotonic()
    try:
        profile = await asyncio.to_thread(memory.profile, device_id)
        text = await asr.transcribe(body, content_type, profile.nickname)
    except ASRUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    logger.info("ASR %.1fs: %s", time.monotonic() - started, text[:80])
    return await run_chat(device_id, text, body)


@app.get("/api/v1/audio/{filename}")
async def audio(filename: str):
    if Path(filename).name != filename or not filename.endswith(".wav"):
        raise HTTPException(status_code=404)
    path = settings.audio_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="audio/wav", filename=filename)


@app.get("/api/v1/device/{device_id}/memory")
async def dump_memory(device_id: str, _: None = Depends(require_device_token)):
    return memory.dump(device_id)


@app.delete("/api/v1/device/{device_id}/memory")
async def reset_memory(device_id: str, _: None = Depends(require_device_token)):
    memory.reset(device_id)
    return {"ok": True, "device_id": device_id}


PREVIEW_HTML = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>桃桃 · 情感交互预览</title>
<style>
:root{--ink:#eaf8ff;--dim:#7fa6b8;--accent:#ffc1d6}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:radial-gradient(900px 600px at 50% -10%,#15394c,#07131b 62%);
 color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;
 display:flex;align-items:center;justify-content:center;padding:28px}
.app{display:flex;gap:46px;align-items:center;max-width:980px;width:100%}
.badge{width:390px;height:390px;border-radius:50%;position:relative;flex:0 0 auto;
 background:#07131b;box-shadow:0 0 0 2px #2b6076,0 30px 80px rgba(0,0,0,.55),inset 0 0 60px rgba(120,220,255,.08)}
.badge img.face{position:absolute;inset:10px;width:370px;height:370px;border-radius:50%}
.badge .status{position:absolute;left:0;right:0;bottom:16px;text-align:center;font-size:11px;letter-spacing:.2em;color:#cdefff}
.side{flex:1;min-width:320px}
h1{font-size:42px;margin:0 0 8px;letter-spacing:.06em}
.sub{color:var(--dim);margin:0 0 22px}
.chat{background:rgba(8,22,32,.6);border:1px solid #1d4254;border-radius:18px;padding:16px;height:230px;overflow:auto;font-size:14px;line-height:1.65}
.msg{margin:0 0 10px}.msg b{color:var(--accent)}
.row{display:flex;gap:10px;margin-top:14px}
input{flex:1;background:#0b2230;border:1px solid #235266;color:var(--ink);border-radius:12px;padding:13px 15px;font-size:15px;outline:none}
button{background:linear-gradient(135deg,#ffd0dd,#ff9dbb);color:#3a1622;border:0;border-radius:12px;padding:0 22px;font-weight:700;font-size:15px;cursor:pointer}
button:disabled{opacity:.5;cursor:wait}
.meta{color:var(--dim);font-size:12px;margin-top:12px}
</style>
<div class="app">
  <div class="badge">
    <img class="face" id="face" src="/assets/faces/neutral.png">
    <div class="status" id="status">TAP TO TALK</div>
  </div>
  <div class="side">
    <h1>桃桃</h1>
    <p class="sub">住在圆屏里的恋爱情感陪伴 · 先接住情绪，再回答</p>
    <div class="chat" id="chat"><p class="msg"><b>桃桃：</b>我在呢。今天想跟我聊点什么？</p></div>
    <div class="row">
      <input id="text" placeholder="对桃桃说一句话…" autocomplete="off">
      <button id="send">说话</button>
    </div>
    <div class="meta" id="meta">ASR → 情绪 → 记忆 → 回复 → 语音</div>
  </div>
</div>
<script>
const EMO = ['neutral','listening','thinking','happy','shy','angry','sad','surprised','excited','playful'];
const FACE = e => `/assets/faces/${e}.png`;
const face=document.getElementById('face');
const status=document.getElementById('status'), chat=document.getElementById('chat');
const meta=document.getElementById('meta'), input=document.getElementById('text'), send=document.getElementById('send');
let audio=null;
function show(e){ if(!EMO.includes(e)) e='neutral'; face.src=FACE(e); }
function add(who,text){const p=document.createElement('p');p.className='msg';p.innerHTML=`<b>${who}：</b>${text.replace(/</g,'&lt;')}`;chat.appendChild(p);chat.scrollTop=chat.scrollHeight;}
async function talk(){
  const text=input.value.trim(); if(!text) return;
  input.value=''; add('你',text); send.disabled=true; show('listening'); status.textContent='LISTENING';
  try{
    const r=await fetch('/api/v1/text',{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer dev-local-token'},body:JSON.stringify({text,device_id:'WEB-PREVIEW'})});
    if(!r.ok) throw new Error(await r.text());
    const d=await r.json();
    show(d.user_emotion); status.textContent='I FEEL YOU';
    await new Promise(r=>setTimeout(r,700));
    show(d.assistant_emotion); status.textContent='SPEAKING';
    add('桃桃',(d.comfort?d.comfort+' ':'')+d.reply);
    meta.textContent=`情绪 ${d.user_emotion} → ${d.assistant_emotion} · 亲密度 ${d.affection} · ${d.stage} · 语音 ${(d.audio_bytes/1024).toFixed(0)}KB`;
    if(audio){audio.pause();}
    audio=new Audio(d.audio_url); audio.play().catch(()=>{});
    audio.onended=()=>{show('neutral');status.textContent='TAP TO TALK';};
  }catch(e){ add('系统','连接后端失败：'+e.message); status.textContent='ERROR'; show('sad'); }
  finally{ send.disabled=false; input.focus(); }
}
send.onclick=talk; input.addEventListener('keydown',e=>{if(e.key==='Enter')talk();});
</script></html>"""
