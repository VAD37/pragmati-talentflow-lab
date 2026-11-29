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
<title>TalentFlow Status Wall</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;700;900&family=Barlow:wght@400;500;600;700&display=swap">
<style>
/* sixonefour labs design system tokens (light only, like the brand). Red means failing; good is said in words. */
:root{color-scheme:light;--background:#ffffff;--surface:#f2f2f2;--border:#e8e8e8;--ink:#0a0a0a;--ink-secondary:#444444;--accent:#e8000d;--on-accent:#ffffff;
--display:"Barlow Condensed","Arial Narrow",Arial,sans-serif;--sans:Barlow,Arial,sans-serif}
*{box-sizing:border-box;border-radius:0}
body{margin:0;background:var(--background);color:var(--ink-secondary);font:400 15px/25.5px var(--sans)}
header{background:var(--accent);color:var(--on-accent);padding:16px max(4vw,16px);display:flex;flex-wrap:wrap;gap:8px 24px;align-items:baseline}
h1,h2{font-family:var(--display);font-weight:900;letter-spacing:-0.01em;text-transform:uppercase;margin:0}
h1{font-size:28px;line-height:1.05}
header span{font:500 12px/20.4px var(--sans);letter-spacing:.14em;text-transform:uppercase;overflow-wrap:anywhere}
header code{font:500 13px/20.4px ui-monospace,monospace;letter-spacing:0;text-transform:none}
main{padding:0 max(4vw,16px) 48px;max-width:1300px;margin:0 auto}
section{border-top:1px solid var(--border);padding-top:24px;margin-top:40px}section:first-child{border-top:0;margin-top:24px}
h2{font-size:23px;line-height:1.05;color:var(--ink);margin-bottom:16px}
.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:16px}
.t{border:1px solid var(--border);padding:16px;background:var(--background)}
.t .lab{display:block;font:500 12px/20.4px var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--ink-secondary)}
.t b{display:block;font:900 clamp(30px,3.6vw,44px)/1 var(--display);letter-spacing:-0.01em;color:var(--ink);font-variant-numeric:tabular-nums;white-space:nowrap;margin:8px 0}
.t .st{display:inline-block;font:700 12px/1 var(--sans);letter-spacing:.14em;text-transform:uppercase;padding:6px 8px}
.bad{border-color:var(--accent)}.bad b{color:var(--accent)}.bad .st{background:var(--accent);color:var(--on-accent)}
.ok .st{color:var(--ink-secondary);padding-left:0}
.warn .st{border:1px solid var(--ink);color:var(--ink)}
.meta{color:var(--ink-secondary);font:400 13px/16.9px var(--sans);margin:16px 0 0;overflow-wrap:anywhere}
</style></head><body><header><h1>TalentFlow production</h1><span id="clock" role="status">connecting...</span><span id="routes"></span></header>
<main id="m"></main><script>
{
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names={ten_carbon_bank:'Carbon Bank',ten_silico_vn:'Silico'};
const word={ok:'OK',bad:'Failing',warn:'Watch'};
const tile=(lab,val,cls)=>`<div class="t ${cls}"><span class="lab">${lab}</span><b>${esc(val)}</b>${cls?`<span class="st">${word[cls]}</span>`:''}</div>`;
function block(title,s,llm,b){const pii=llm?llm.pii_hits:0;
return `<section><h2>${esc(title)}</h2><div class="row">${tile('Success',s.success_pct+'%',s.success_pct>=b.success_pct?'ok':'bad')}${tile('P99 latency',s.p99_ms+' ms',s.p99_ms<=b.p99_ms?'ok':'bad')}${tile('Cost per eval','$'+s.cost_per_eval.toFixed(4),s.cost_per_eval<=b.cost_per_eval?'ok':'bad')}${tile('Data leaks',s.leaks,s.leaks?'bad':'ok')}${tile('PII sent to LLM',pii,pii?'bad':'ok')}${tile('Auto-rejected',s.auto_rejected,s.auto_rejected?'bad':'ok')}${tile('Fallback share',s.fallback_pct+'%',s.fallback_pct>50?'warn':'')}${tile('Requests',s.requests,'')}</div>
<p class="meta">Versions served: ${esc(Object.entries(s.versions).map(([k,v])=>k+' '+v).join(', ')||'none')} · slots: ${esc(Object.entries(s.served_by).map(([k,v])=>k+' '+v).join(', ')||'none')} · failed ${s.failed} · 4xx ${s.client_errors}</p></section>`}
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
