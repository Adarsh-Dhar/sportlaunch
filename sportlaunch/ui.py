"""Minimal web UI over the same store/engine/policy the CLI uses.

Run:  python -m sportlaunch.ui --db t1.db --port 8000
Then open http://127.0.0.1:8000
"""
import argparse, asyncio, json, os, threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .adapters import Live, Simulator
from .engine import Engine
from .policy import decide
from .store import Store

ROOT = Path.cwd()
app = FastAPI(title="SportLaunch")
locks = {}
locks_guard = threading.Lock()
running = set()


def dbpath(name):
    p = (ROOT / name).resolve()
    if p.parent != ROOT.resolve() or p.suffix != ".db" or not p.exists():
        raise HTTPException(400, f"unknown database {name!r} (expected a .db file in {ROOT})")
    return p


def engine_for(db):
    store = Store(str(dbpath(db)))
    existing = store.find("programme")
    live = bool(existing and existing[0]["mode"] == "live")
    return Engine(store, Live(store) if live else Simulator(store))


def launch(db, coro_factory):
    """Run engine work in a background thread; UI keeps responding."""
    with locks_guard:
        if db in running:
            raise HTTPException(409, "engine already running for this database")
        running.add(db)
    def worker():
        try:
            asyncio.run(coro_factory(engine_for(db)))
        finally:
            running.discard(db)
    threading.Thread(target=worker, daemon=True).start()


class Start(BaseModel):
    db: str
    goal: str
    budget: float = 1_000_000


class Db(BaseModel):
    db: str


class Decide(BaseModel):
    db: str
    id: str
    approve: bool


class Answer(BaseModel):
    db: str
    id: str
    text: str


class Event(BaseModel):
    db: str
    text: str


@app.get("/api/databases")
def databases():
    return sorted(p.name for p in ROOT.glob("*.db"))


def _safe(v):
    """JSON-safe copy of a store record."""
    return v


def approval_context(engine, a):
    """The evidence a human needs to decide an approval: related records, the
    expected recipient, the actual evidence sender, dates, prices and sources."""
    from .tools import domain as d
    s = engine.store
    tool_name, args = a.get("tool"), a.get("args") or {}
    ctx = {}
    if a.get("campaign"):
        camp = a["campaign"]
        ctx["campaign"] = {k: camp.get(k) for k in
                           ("recipients", "approved_recipients", "subject", "tool",
                            "max_messages", "expires_at", "approved_by")}
    try:
        if tool_name == "verify_safety_check":
            t, c = args.get("tournament"), args.get("check")
            ctx["check"] = s.get(f"safety-{t}-{c}")
            if c == "weather":
                ctx["weather"] = _sorted([w for w in s.find("weather_check", tournament=t)],
                                         lambda r: (r.get("on_date"), r.get("retrieved_at")))
            elif c == "first_aid_cover":
                ctx["medical_coverage"] = d.check_medical_coverage(t)["data"]
            elif c == "venue_documents":
                ctx["documents"] = s.find("venue_doc", tournament=t)
            elif c == "emergency_contacts":
                ctx["contacts"] = s.find("emergency_contacts", tournament=t)
                ctx["authorised_leads"] = [c2["id"] for c2 in d._lead_contacts(t)]
        elif tool_name == "request_safety_signoff":
            t = args.get("tournament")
            ctx["checklist"] = {c: (s.get(f"safety-{t}-{c}") or {}).get("status", "not_started")
                                for c in d.CHECKS}
            ctx["derived"] = d._derived_checks(t)
            try:
                d._safety_ready(t)
                ctx["readiness"] = "ready"
            except Exception as exc:
                ctx["readiness"] = f"blocked: {exc}"
        elif tool_name == "verify_medical_credentials":
            b = s.get(args.get("booking_id") or "")
            ctx["booking"] = b
            ctx["credentials"] = s.find("medical_credential", booking=(b or {}).get("id"))
        elif tool_name == "record_medical_booking":
            ctx["provider"] = s.get(args.get("contact_id") or "")
            ctx["quotes"] = s.find("medical_quote", provider_contact=args.get("contact_id"),
                                   on_date=args.get("on_date"))
        elif tool_name == "mark_booking_confirmed":
            b = s.get(args.get("booking_id") or "")
            ctx["booking"] = b
            v = s.get((b or {}).get("venue") or "")
            ctx["venue"] = {k: v.get(k) for k in ("id", "name", "contact")} if v else None
            req = s.get((b or {}).get("request_interaction") or "")
            ctx["booking_request"] = req
            ev = s.get(args.get("evidence_id") or "")
            ctx["evidence_reply"] = {k: ev.get(k) for k in ("id", "source", "text", "contact")} if ev else None
        elif tool_name in ("approve_participant", "verify_participant_age", "verify_guardian_consent"):
            p = s.get(args.get("participant_id") or "")
            ctx["participant"] = {k: p.get(k) for k in
                                  ("id", "team", "tournament", "consent", "approved", "age_check")}
            if tool_name == "verify_guardian_consent":
                ev = s.get(args.get("evidence_id") or "")
                ctx["evidence_reply"] = {k: ev.get(k) for k in ("id", "source", "text", "contact")} if ev else None
        elif tool_name == "verify_venue_documents":
            ctx["documents"] = [s.get(i) for i in args.get("document_ids") or []]
        elif tool_name == "designate_event_lead":
            ctx["contact"] = s.get(args.get("contact_id") or "")
            ctx["tournament"] = args.get("tournament")
        elif tool_name == "acknowledge_incident":
            ctx["incident"] = s.get(args.get("incident_id") or "")
        elif tool_name == "record_weather_decision":
            ctx["forecast"] = _sorted([w for w in s.find("weather_check", tournament=args.get("tournament"),
                                                        on_date=args.get("on_date"))],
                                      lambda r: r.get("retrieved_at"))
    except Exception as exc:
        ctx["context_error"] = str(exc)
    return ctx


def _sorted(items, key):
    return sorted((i for i in items if i), key=key)


@app.get("/api/state")
def state(db: str):
    engine = engine_for(db)                 # sets RT.store/adapter for domain reads
    store = engine.store
    def rows(kind, n=500):
        return store.find(kind)[:n]
    approvals = []
    for a in rows("approval"):
        item = dict(a)
        item["context"] = approval_context(engine, a)
        approvals.append(item)
    return {
        "running": db in running,
        "programme": store.find("programme"),
        "tasks": rows("task"),
        "approvals": approvals,
        "questions": rows("question"),
        "interactions": rows("interaction"),
        "audit": rows("audit", 200),
    }


@app.post("/api/start")
def start(body: Start):
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    dbpath(body.db)
    async def go(engine):
        await engine.start(body.goal, body.budget)
    launch(body.db, lambda e: go(e))
    return {"ok": True}


@app.post("/api/resume")
def resume(body: Db):
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        raise HTTPException(400, "Set GOOGLE_API_KEY first")
    dbpath(body.db)
    async def go(engine):
        await engine.run()
    launch(body.db, lambda e: go(e))
    return {"ok": True}


@app.post("/api/decide")
def approve_or_reject(body: Decide):
    engine_for(body.db)          # sets RT.store/adapter for decide()
    try:
        result = decide(body.id, body.approve)
    except Exception as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "result": result}


@app.post("/api/answer")
def answer(body: Answer):
    store = Store(str(dbpath(body.db)))
    q = store.update(body.id, answer=body.text)
    task = store.get(q["task"]) if q["task"] else None
    if task:
        store.update(task["id"], status="pending", attempts=0,
                     notes=task["notes"] + [f"{q['text']} -> {body.text}"])
    else:
        store.add("event", source="human", text=f"{q['text']} -> {body.text}",
                  task="", handled=False, simulated=True)
    return {"ok": True}


@app.post("/api/event")
def event(body: Event):
    Store(str(dbpath(body.db))).add("event", source="human", text=body.text,
                                    task="", handled=False, simulated=True)
    return {"ok": True}


PAGE = """<!doctype html><meta charset=utf-8><title>SportLaunch</title>
<style>
body{font:14px/1.4 -apple-system,monospace;margin:16px;max-width:1100px}
table{border-collapse:collapse;width:100%;margin:8px 0 20px}
td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}
th{background:#f0f0f0} pre{white-space:pre-wrap;font-size:12px;max-width:520px}
button{cursor:pointer} .pend{background:#fff3cd}.done{background:#d4edda}
.failed,.blocked{background:#f8d7da}.needs_approval{background:#cce5ff}
input,textarea{width:100%;box-sizing:border-box} section{margin-bottom:24px}
h2{border-bottom:1px solid #ccc}
</style>
<h1>SportLaunch</h1>
<div>DB: <select id=db></select>
<button onclick="startRun('resume')">Resume</button>
<span id=running></span></div>
<section><h2>New programme</h2>
<input id=goal placeholder="Goal..." style="width:70%">
<input id=budget type=number value=1000000 style="width:10em">
<button onclick="startRun('start')">Start</button></section>
<section><h2>Approvals</h2><div id=approvals></div></section>
<section><h2>Questions</h2><div id=questions></div></section>
<section><h2>Tasks</h2><div id=tasks></div></section>
<section><h2>Interactions</h2><div id=interactions></div></section>
<section><h2>Audit log</h2><div id=audit></div></section>
<section><h2>Inject event</h2>
<input id=eventtext placeholder='e.g. "Demo Coach A has cancelled"'>
<button onclick="post('/api/event',{db:db.value,text:eventtext.value})">Send</button></section>
<script>
const db=document.getElementById('db');let cur='';
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const j=(o)=>JSON.stringify(o,null,1);
async function api(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const t=await r.text();if(!r.ok)alert(t);return t}
async function post(path,body){await api(path,body);refresh()}
async function startRun(kind){
 if(kind=='start')await api('/api/start',{db:db.value,goal:goal.value,budget:+budget.value});
 else await api('/api/resume',{db:db.value}); refresh();}
async function refresh(){
 if(!db.value)return;
 const s=await (await fetch('/api/state?db='+db.value)).json();
 running.textContent=s.running?' — engine running…':'';
 approvals.innerHTML='<table><tr><th>id</th><th>tier</th><th>tool</th><th>args</th><th>context / evidence</th><th>agent/task</th><th></th></tr>'+
  s.approvals.filter(a=>a.decision=='pending').map(a=>`<tr class=pend><td>${a.id}</td><td>R${a.tier}</td><td>${esc(a.tool)}</td><td><pre>${esc(j(a.args))}</pre></td><td><pre>${esc(j(a.context||{}))}</pre></td><td>${esc(a.agent)}<br>${esc(a.task)}</td><td><button onclick="post('/api/decide',{db:db.value,id:'${a.id}',approve:true})">Approve</button> <button onclick="post('/api/decide',{db:db.value,id:'${a.id}',approve:false})">Reject</button></td></tr>`).join('')+'</table>';
 questions.innerHTML='<table><tr><th>question</th><th>answer</th><th></th></tr>'+
  s.questions.map(q=>`<tr><td>${esc(q.text)}<br><small>${esc(q.id)}</small></td><td><input id="ans-${q.id}" value="${esc(q.answer||'')}"></td><td><button onclick="post('/api/answer',{db:db.value,id:'${q.id}',text:document.getElementById('ans-${q.id}').value)})">Save</button></td></tr>`).join('')+'</table>';
 tasks.innerHTML='<table><tr><th>agent</th><th>status</th><th>objective</th><th>summary</th></tr>'+
  s.tasks.map(t=>`<tr class=${t.status}><td>${esc(t.agent)}</td><td>${t.status}</td><td>${esc(t.objective)}</td><td><pre>${esc(t.summary||'')}</pre>${(t.notes||[]).slice(-2).map(n=>'<pre>'+esc(n)+'</pre>').join('')}</td></tr>`).join('')+'</table>';
 interactions.innerHTML='<table><tr><th>dir</th><th>from</th><th>text</th><th>task</th></tr>'+
  s.interactions.slice(-50).reverse().map(i=>`<tr><td>${i.direction}</td><td>${esc(i.source)}</td><td>${esc(i.text)}</td><td>${esc(i.task)}</td></tr>`).join('')+'</table>';
 audit.innerHTML='<table><tr><th>time</th><th>agent</th><th>tool</th><th>status</th></tr>'+
  s.audit.slice(-100).reverse().map(a=>`<tr><td>${esc(a.created)}</td><td>${esc(a.agent)}</td><td>${esc(a.tool)}</td><td>${a.result.status}</td></tr>`).join('')+'</table>';
}
async function init(){
 const dbs=await (await fetch('/api/databases')).json();
 db.innerHTML=dbs.map(d=>`<option ${d==cur?'selected':''}>${d}</option>`).join('');
 if(!db.value&&dbs.length)db.selectedIndex=0;
 cur=db.value; refresh(); setInterval(refresh,3000);
}
init();
</script>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1",
                   help="bind address (localhost only unless SPORTLAUNCH_ALLOW_REMOTE=1)")
    args = p.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") \
            and os.environ.get("SPORTLAUNCH_ALLOW_REMOTE") != "1":
        p.error("Refusing to expose SportLaunch beyond localhost. "
                "Set SPORTLAUNCH_ALLOW_REMOTE=1 to override (not recommended for the MVP).")
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port)
