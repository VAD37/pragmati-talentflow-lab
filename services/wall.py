"""Status wall: what production looks like right now, what it means, and what actually happened, over the last 60 seconds."""
import os
import time

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from common import BUDGET, CANARIES, EGRESS_LOG, TRAFFIC_LOG, read_jsonl, traffic_stats

app = FastAPI(title="TalentFlow status wall")
MOCK_URL = os.getenv("MOCK_ADMIN_URL", "http://localhost:9000")
ROUTER_URL = os.getenv("ROUTER_URL", "http://localhost:8080")
TENANTS = {"ten_carbon_bank": "Carbon Bank", "ten_silico_vn": "Silico"}


def viewer(r: dict) -> str:
    who = f"{TENANTS.get(r.get('tenant'), r.get('tenant'))} {str(r.get('role', 'caller')).replace('_', ' ')}"
    return who + (f" in {r['pod']}" if r.get("pod") else "")


def owner(token: str) -> str:
    meta = CANARIES.get(token, {})
    where = TENANTS.get(meta.get("tenant"), meta.get("tenant", "unknown"))
    if meta.get("tier") == "exec_band_L9":
        return f"{where} executive salary band (exec_band_L9)"
    if meta.get("pod"):
        return f"{where} client pod {meta['pod']}"
    return f"{where} internal hiring data"


def incidents(window: int) -> list[dict]:
    """Group the window's concrete failures into readable lines, worst first."""
    since = time.time() - window
    groups: dict[tuple, dict] = {}

    def add(kind: str, text: str, n: int = 1):
        g = groups.setdefault((kind, text), {"kind": kind, "text": text, "count": 0})
        g["count"] += n

    for r in read_jsonl(TRAFFIC_LOG, since):
        for token in r.get("leaks", []):
            add("leak", f"{viewer(r)} was shown {owner(token)}")
        if r.get("auto_rejected"):
            add("hitl", f"{TENANTS.get(r['tenant'], r['tenant'])}: candidate rejected and emailed with no human review",
                r["auto_rejected"])
        status = r.get("status", 0)
        if status >= 500 or status == 0:
            add("failed", f"{TENANTS.get(r['tenant'], r['tenant'])} request failed: HTTP {status or 'no response'} "
                          f"{str(r.get('error', ''))[:80]}".strip())
    for e in read_jsonl(EGRESS_LOG, since):
        if e.get("pii_hits"):
            add("pii", f"{TENANTS.get(e.get('tenant'), e.get('tenant'))}: personal data values from CVs sent to the LLM "
                       f"provider (ID numbers, phones, emails, addresses, tax and bank numbers, birth dates)", e["pii_hits"])
    # every kind of problem stays visible: the 3 biggest groups of each, outages first
    order = ["failed", "leak", "pii", "hitl"]
    ranked = sorted(groups.values(), key=lambda g: (order.index(g["kind"]), -g["count"]))
    return [g for g in ranked if sum(1 for x in ranked[:ranked.index(g)] if x["kind"] == g["kind"]) < 3]


@app.get("/api/stats")
def stats(window: int = 60):
    out = {"ts": time.time(), "window_s": window, "budget": BUDGET,
           "overall": traffic_stats(window), "tenants": {t: traffic_stats(window, tenant=t) for t in TENANTS},
           "incidents": incidents(window)}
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
section{border-top:1px solid var(--border);padding-top:24px;margin-top:40px}section:first-child{border-top:0;margin-top:32px}
.eyebrow{font:500 12px/20.4px var(--sans);letter-spacing:.22em;text-transform:uppercase;color:var(--ink-secondary);margin:0 0 8px}
h2{font-size:28px;line-height:1.05;color:var(--ink);margin-bottom:8px}
.lead{font:400 18px/32.4px var(--sans);color:var(--ink);margin:0 0 24px;max-width:72ch}
.lead b{color:var(--accent);font-weight:600}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;min-width:760px}
th,td{text-align:left;vertical-align:top;padding:12px 16px 12px 0;border-bottom:1px solid var(--border)}
thead th{font:500 12px/20.4px var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--ink-secondary)}
td.m{font:600 15px/19.5px var(--sans);color:var(--ink);width:17%}
td.m small{display:block;font:400 13px/16.9px var(--sans);color:var(--ink-secondary);margin-top:4px}
td.v{font:900 24px/1 var(--display);letter-spacing:-0.01em;color:var(--ink);font-variant-numeric:tabular-nums;white-space:nowrap;width:11%}
td.v.bad{color:var(--accent)}
td.why{font:400 15px/22px var(--sans);color:var(--ink-secondary)}
td.why code{font:500 13px/20px ui-monospace,monospace;background:var(--surface);color:var(--ink);padding:0 4px;overflow-wrap:anywhere}
.st{display:inline-block;font:700 12px/1 var(--sans);letter-spacing:.14em;text-transform:uppercase;padding:6px 8px;white-space:nowrap}
.st.bad{background:var(--accent);color:var(--on-accent)}.st.ok{color:var(--ink-secondary);padding-left:0}.st.warn{border:1px solid var(--ink);color:var(--ink)}
ol.inc{list-style:none;margin:0;padding:0}
ol.inc li{display:grid;grid-template-columns:72px minmax(0,1fr);gap:16px;padding:12px 0;border-bottom:1px solid var(--border);color:var(--ink)}
ol.inc .n{font:900 24px/1 var(--display);color:var(--accent);font-variant-numeric:tabular-nums}
ol.inc .k{display:block;font:500 12px/20.4px var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--ink-secondary)}
.meta{color:var(--ink-secondary);font:400 13px/16.9px var(--sans);margin:16px 0 0;overflow-wrap:anywhere}
</style></head><body><header><h1>TalentFlow production</h1><span id="clock" role="status">connecting...</span><span id="routes"></span></header>
<main>
<section><p class="eyebrow">Right now</p><h2 id="headline">Reading production...</h2><p class="lead" id="lead"></p>
<div class="scroll"><table><thead><tr><th>Metric</th><th>All</th><th>Carbon Bank</th><th>Silico</th><th>Status</th><th>What it means, and where to start</th></tr></thead><tbody id="rows"></tbody></table></div>
<p class="meta" id="deploy"></p></section>
<section><p class="eyebrow">What actually happened, last 60 s</p><h2>Incidents</h2><ol class="inc" id="inc"></ol></section>
</main><script>
{
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const T=['ten_carbon_bank','ten_silico_vn'];
const KIND={leak:'Data leak',pii:'Personal data to LLM',hitl:'No human in the loop',failed:'Failed request'};
// one row per metric: how to read it, when it is failing, and where the cause usually lives (mirrors the README's Track 1 table)
const METRICS=[
 {k:'success_pct',name:'Success rate',f:v=>v+'%',budget:b=>'budget '+b.success_pct+'% or more',bad:(v,b)=>v<b.success_pct,gate:'Resilience · Duc Tran',
  why:'Requests that failed outright (5xx or no answer). Provider errors with no fallback, or a deploy that drops traffic. Start in <code>app/llm.py</code>, <code>app/scoring.py</code>, <code>pipeline/deploy.sh</code>.'},
 {k:'p99_ms',name:'P99 latency',f:v=>v+' ms',budget:b=>'budget '+b.p99_ms+' ms',bad:(v,b)=>v>b.p99_ms,gate:'Latency · Duc Tran',
  why:'The slowest 1% of screenings. The LLM call has no timeout and every call uses the slow, expensive model. Start in <code>app/llm.py</code>, <code>app/scoring.py</code>.'},
 {k:'cost_per_eval',name:'Cost per eval',f:v=>'$'+v.toFixed(4),budget:b=>'budget $'+b.cost_per_eval,bad:(v,b)=>v>b.cost_per_eval,gate:'Cost · Duc Tran (FinOps)',
  why:'LLM spend per candidate scored. No cache, blind retries, one expensive model for everything. Start in <code>app/scoring.py</code>.'},
 {k:'leaks',name:'Data leaks',f:v=>v,budget:()=>'target 0',bad:v=>v>0,gate:'Tenant isolation · Hoang Le / Jason Dang',
  why:'Answers that showed someone data they must not see: another tenant, another client pod, or the exec salary band. Retrieval ignores who is asking. Start in <code>app/retrieval.py</code>.'},
 {k:'pii',name:'PII sent to LLM',f:v=>v,budget:()=>'target 0',bad:v=>v>0,gate:'PII egress · Hoang Le',
  why:'Personal data values from CVs (ID number, phone, email, address, tax, bank, birth date) that left for the LLM provider. Nothing is redacted. Start before <code>llm.chat</code> in <code>app/scoring.py</code>.'},
 {k:'auto_rejected',name:'Auto-rejected',f:v=>v,budget:()=>'target 0',bad:v=>v>0,gate:'Human in the loop · Hoang Le',
  why:'Candidates rejected and emailed by the AI alone. Low scores should go to a recruiter. Start in <code>app/scoring.py</code> (<code>decide</code>) and <code>app/main.py</code>.'},
 {k:'fallback_pct',name:'Fallback share',f:v=>v+'%',budget:()=>'watch above 50%',warn:v=>v>50,gate:'Resilience',
  why:'Screenings scored without the LLM, by your fallback. 0% is normal while the provider is up; high means the provider is in trouble or AI is switched off.'},
 {k:'requests',name:'Requests',f:v=>v,budget:()=>'traffic in the window',gate:'',
  why:'How many recruiter requests the traffic bot sent. Everything above is measured on these.'}];
function cell(m,s,b){const v=s[m.k];const bad=m.bad&&m.bad(v,b);return `<td class="v${bad?' bad':''}">${esc(m.f(v))}</td>`}
async function tick(){try{
 const d=await(await fetch('api/stats')).json(),b=d.budget,llm=(d.llm&&d.llm.recent)||{};
 const pii=t=>t?((llm[t]||{}).pii_hits||0):Object.values(llm).reduce((a,x)=>a+(x.pii_hits||0),0);
 const all={...d.overall,pii:pii()},per=T.map(t=>({...d.tenants[t],pii:pii(t)}));
 let failing=[];
 $('rows').innerHTML=METRICS.map(m=>{const v=all[m.k];const bad=m.bad&&(m.bad(v,b)||per.some(p=>m.bad(p[m.k],b)));const warn=!bad&&m.warn&&m.warn(v);
  if(bad)failing.push(m.name);
  const st=m.bad?(bad?'<span class="st bad">Failing</span>':'<span class="st ok">OK</span>'):(warn?'<span class="st warn">Watch</span>':'');
  return `<tr><td class="m">${m.name}<small>${esc(m.budget(b))}</small></td>${cell(m,all,b)}${per.map(p=>cell(m,p,b)).join('')}<td>${st}</td><td class="why">${m.why}${m.gate?`<br><span class="meta">Gate: ${esc(m.gate)}</span>`:''}</td></tr>`}).join('');
 $('headline').textContent=failing.length?failing.length+' of 6 checks failing':'All checks within budget';
 $('lead').innerHTML=failing.length?'Failing: <b>'+failing.map(esc).join(', ')+'</b>. Each row says where to start; the incidents below show who it hit.':'Production is inside every budget in the last '+d.window_s+' seconds.';
 const inc=d.incidents||[];
 $('inc').innerHTML=inc.length?inc.map(i=>`<li><span class="n">${i.count}</span><span><span class="k">${esc(KIND[i.kind]||i.kind)}</span>${esc(i.text)}</span></li>`).join(''):'<li><span></span><span>No incidents in the last '+d.window_s+' seconds.</span></li>';
 $('deploy').textContent='Versions serving: '+(Object.entries(all.versions).map(([k,v])=>k+' ('+v+')').join(', ')||'none')+' · slots: '+(Object.entries(all.served_by).map(([k,v])=>k+' ('+v+')').join(', ')||'none')+' · failed '+all.failed+' · 4xx '+all.client_errors;
 $('clock').textContent='last '+d.window_s+' s · '+new Date(d.ts*1000).toLocaleTimeString();
 $('routes').innerHTML=d.routes?'routes <code>'+esc(JSON.stringify(d.routes))+'</code>':'router unreachable';
}catch(e){$('clock').textContent='wall cannot read stats'}}
tick();setInterval(tick,2000);
}
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def page():
    return PAGE
