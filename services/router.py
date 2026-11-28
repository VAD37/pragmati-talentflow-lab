"""Production router: sends each request to the blue or green app slot by per-tenant weight.

Routes live in .lab/data/routes.json and are re-read every second, so weight changes apply live:
  {"default": {"blue": 100}, "tenants": {"ten_silico_vn": {"blue": 90, "green": 10}}}
Change them with:  ./lab/stack route set ten_silico_vn blue=90 green=10
"""
import json
import os
import random
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from common import DATA_DIR

app = FastAPI(title="TalentFlow router")
ROUTES_FILE = DATA_DIR / "routes.json"
UPSTREAMS = json.loads(os.getenv("UPSTREAMS", '{"blue": "http://localhost:8001", "green": "http://localhost:8002"}'))
CLIENT = httpx.AsyncClient(timeout=30)
_cache = {"at": 0.0, "routes": {"default": {"blue": 100}, "tenants": {}}}


def routes() -> dict:
    if time.time() - _cache["at"] > 1:
        try:
            _cache["routes"] = json.loads(ROUTES_FILE.read_text())
        except Exception:
            pass
        _cache["at"] = time.time()
    return _cache["routes"]


def pick(tenant: str | None) -> str:
    table = routes()
    weights = table.get("tenants", {}).get(tenant or "", table.get("default", {"blue": 100}))
    live = {c: w for c, w in weights.items() if w > 0}
    if not live:
        return "blue"
    return random.choices(list(live), weights=list(live.values()))[0]


@app.get("/router/routes")
def show_routes():
    return routes()


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    body = await request.body()
    tenant = request.headers.get("X-Tenant-Id")
    if not tenant and body:
        try:
            tenant = json.loads(body).get("tenant_id")
        except Exception:
            tenant = None
    color = pick(tenant)
    url = f"{UPSTREAMS[color]}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")}
    try:
        upstream = await CLIENT.request(request.method, url, params=request.query_params, content=body, headers=headers)
    except httpx.TimeoutException:
        return JSONResponse({"error": "upstream_timeout", "slot": color}, status_code=504, headers={"X-Served-By": color})
    except httpx.HTTPError:
        return JSONResponse({"error": "upstream_unavailable", "slot": color}, status_code=502, headers={"X-Served-By": color})
    out_headers = {k: v for k, v in upstream.headers.items() if k.lower() in ("content-type",)}
    out_headers["X-Served-By"] = color
    return Response(upstream.content, status_code=upstream.status_code, headers=out_headers)
