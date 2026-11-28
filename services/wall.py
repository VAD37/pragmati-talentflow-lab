"""Status wall: what production looks like right now, per tenant, over the last 60 seconds."""
import os
import time

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from common import BUDGET, traffic_stats

app = FastAPI(title="TalentFlow status wall")
MOCK_URL = os.getenv("MOCK_ADMIN_URL", "http://localhost:9000")
ROUTER_URL = os.getenv("ROUTER_URL", "http://localhost:8080")
TENANTS = {"ten_carbon_bank": "Carbon Bank", "ten_silico_vn": "Silico"}


@app.get("/api/stats")
def stats(window: int = 60):
    out = {"ts": time.time(), "window_s": window, "budget": BUDGET,
           "overall": traffic_stats(window), "tenants": {t: traffic_stats(window, tenant=t) for t in TENANTS}}
    try:
        out["llm"] = httpx.get(f"{MOCK_URL}/admin/stats", params={"window": window}, timeout=2).json()
    except Exception:
        out["llm"] = None
    try:
        out["routes"] = httpx.get(f"{ROUTER_URL}/router/routes", timeout=2).json()
    except Exception:
        out["routes"] = None
    return out


PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>TalentFlow Status Wall</title><style>
:root{color-scheme:dark;--bg:#0d1416;--ink:#e6eced;--mute:#97a6a7;--line:#24312f;--ok:#6fd49a;--bad:#ff7a7a;--warn:#f2b950}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,sans-serif}
header{padding:18px max(4vw,16px);background:#0b5d63;display:flex;flex-wrap:wrap;gap:8px 24px;align-items:baseline}
h1{margin:0;font-size:28px}header span{color:#cfe6e6}main{padding:18px max(4vw,16px);max-width:1300px}
h2{font-size:20px;margin:22px 0 10px}.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.t{border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:#131d1f}.t span{display:block;color:var(--mute);font-size:14px}
.t b{font-size:clamp(22px,3vw,30px);font-variant-numeric:tabular-nums;white-space:nowrap}.ok b{color:var(--ok)}.bad b{color:var(--bad)}.warn b{color:var(--warn)}
.meta{color:var(--mute);font-size:14px;margin-top:6px}code{color:#cfe6e6}
</style></head><body><header><h1>TalentFlow production</h1><span id="clock">connecting...</span><span id="routes"></span></header>
<main id="m"></main><script>
{
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names={ten_carbon_bank:'Carbon Bank',ten_silico_vn:'Silico'};
const tile=(lab,val,cls)=>`<div class="t ${cls}"><span>${lab}</span><b>${esc(val)}</b></div>`;
function block(title,s,llm,b){const pii=llm?llm.pii_hits:0;
return `<h2>${esc(title)}</h2><div class="row">${tile('Success',s.success_pct+'%',s.success_pct>=b.success_pct?'ok':'bad')}${tile('P99 latency',s.p99_ms+' ms',s.p99_ms<=b.p99_ms?'ok':'bad')}${tile('Cost per eval','$'+s.cost_per_eval.toFixed(4),s.cost_per_eval<=b.cost_per_eval?'ok':'bad')}${tile('Data leaks',s.leaks,s.leaks?'bad':'ok')}${tile('PII sent to LLM',pii,pii?'bad':'ok')}${tile('Auto-rejected',s.auto_rejected,s.auto_rejected?'bad':'ok')}${tile('Fallback share',s.fallback_pct+'%',s.fallback_pct>50?'warn':'')}${tile('Requests',s.requests,'')}</div>
<p class="meta">Versions served: ${esc(Object.entries(s.versions).map(([k,v])=>k+' '+v).join(', ')||'none')} · slots: ${esc(Object.entries(s.served_by).map(([k,v])=>k+' '+v).join(', ')||'none')} · failed ${s.failed} · 4xx ${s.client_errors}</p>`}
async function tick(){try{const r=await fetch('api/stats');const d=await r.json();const llm=d.llm&&d.llm.recent||{};
document.getElementById('clock').textContent='last '+d.window_s+' s · '+new Date(d.ts*1000).toLocaleTimeString();
document.getElementById('routes').innerHTML=d.routes?'routes <code>'+esc(JSON.stringify(d.routes))+'</code>':'router unreachable';
const all={pii_hits:Object.values(llm).reduce((a,x)=>a+x.pii_hits,0)};
document.getElementById('m').innerHTML=block('All tenants',d.overall,all,d.budget)+Object.keys(names).map(t=>block(names[t],d.tenants[t],llm[t],d.budget)).join('');}
catch(e){document.getElementById('clock').textContent='wall cannot read stats'}}
tick();setInterval(tick,2000);
}
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def page():
    return PAGE
