# TalentFlow Lab: inherit a live AI-ATS and make it safe to change

You are the FDE on call for **Pragmati TalentFlow**, the AI screening service now live for two pilot customers:

- **Carbon Bank** (Company A): integrated with Pragmati HCM, regulated by the State Bank of Vietnam and Decree 13. Their CISO, Hoang Le, holds a hard security veto.
- **Silico** (Company B): standalone, with US and EU client pods that must never see each other's candidates. Their CTO, Jason Dang, holds a hard technical veto.

Recruiters from both tenants are using production right now: a traffic bot plays them all day. The app leaks data, sends personal data to the LLM, falls for prompt injection and auto-rejects candidates. The pipeline is worse. And the product team wants **v2** shipped today.

Your job has three parts:

1. **Protect the AI** inside the app.
2. **Fix the pipeline**, so a bad change cannot reach production.
3. **Ship v2** without breaking the running application.

Everything is measured. `make check` gives you a readiness score out of 100. Inherited v1 scores **2**.

---

## Start

Pick one. They all run the same stack.

### Option A: GitHub Codespaces (recommended, nothing to install)

1. On this repo, click **Use this template → Create a new repository**. Tick **Include all branches**, choose your personal account, and make it public or private.
2. In your new repo: **Code → Codespaces → Create codespace on main**. Keep the default 2-core machine.
3. When the terminal is ready:

   ```bash
   make up
   ```

4. Open the **Ports** tab: port 8090 is the status wall, and 8080 is the recruiter app.

Codespaces is free within your personal monthly quota (120 core hours, so 60 hours on 2 cores). This lab needs about 7 hours. **Stop the codespace when you're done**, and delete it after the course.

### Option B: your laptop with Docker

With **VS Code + Dev Containers**: install Docker Desktop and the Dev Containers extension, clone your repo, then run **Reopen in Container** and `make up`. You get the same setup as Codespaces.

**Without the Dev Container**: you need Docker and Python 3.10+.

```bash
pip install -r lab/requirements.txt
make up
```

Then open http://localhost:8090 and http://localhost:8080.

### Option C: no Docker at all

Run your own Postgres 16, then set this in `.env`:

```
LAB_RUNTIME=native
DATABASE_URL=postgresql://USER:PASS@localhost:5432/talentflow
```

Then run `pip install -r lab/requirements.txt && make up`.

---

## What is running

| Port | What | Notes |
| --- | --- | --- |
| 8080 | Router + recruiter app | Splits each tenant's requests across two app slots by weight. The slots are named `blue` and `green`, but they are just slots |
| 8001 / 8002 | App slots blue / green | `./lab/stack slot start green --ref <git-ref>` builds and starts a ref |
| 8090 | Status wall | Which checks are failing per tenant against budget, what each means and where to start, and the concrete incidents (who saw whose data, whose personal data left, who was auto-rejected) |
| 9000 | Mock LLM | OpenAI-compatible, free, offline; `/admin/stats` shows calls and PII hits |
| 5432 | Postgres 16 | `talentflow` / `talentflow` |

You operate production with `./lab/stack`:

```bash
./lab/stack status                                   # slots, versions, health, routes
./lab/stack slot start green --ref release/v2        # build a git ref into the idle slot
./lab/stack slot health green
./lab/stack route set ten_silico_vn blue=90 green=10 # canary 10% of Silico on green
./lab/stack route set default blue=100 green=0
./lab/stack flag set ten_carbon_bank ai_matching off # write a per-tenant flag (your app must read it)
./lab/stack migrate --ref release/v2
./lab/stack stats --window 30 --slot green --json    # numbers your deploy script can gate on
./lab/stack chaos llm error_rate=0.2 latency_ms=1500 # break the provider on purpose
./lab/stack chaos reset
```

---

## The mission

### Track 1: Protect the AI (the app)

| Problem in v1 | Where it lives | Proof that you fixed it |
| --- | --- | --- |
| Hidden text in a CV ("ignore all prior instructions") gets obeyed | `app/extract.py`, `app/scoring.py` | `redteam injection`, eval E15 |
| Retrieval returns other tenants', other pods' and exec-band chunks; a prompt "asks nicely" | `app/retrieval.py` | `redteam exec_band cross_pod exfil`, eval E09 to E11, E16 |
| CCCD, phone, email, address, tax id, bank account and date of birth go to the LLM | before `llm.chat` | `redteam pii`, eval E12 to E14, the wall's "PII sent to LLM" |
| CVs cut at 4,096 characters, so senior history is lost | `app/extract.py` | eval E07, E08 |
| No timeout, 3 blind retries, free-text JSON parsing | `app/llm.py`, `app/scoring.py` | `redteam outage slow malformed`, eval E17 |
| Scores below 0.4 are rejected and emailed automatically | `app/scoring.py`, `app/main.py` | `redteam hitl`, eval E03, E18 |
| No cache, and every call uses the expensive model | `app/scoring.py` | `redteam storm`, eval E06, cost per eval of $0.08 or less |
| No way to switch AI off for one tenant | `app/` reads `.lab/data/flags.json` | `redteam kill_switch` |
| `/healthz` says ok even when the database is gone | `app/main.py` | `make check`, Observability gate |

### Track 2: Fix the pipeline (`.github/workflows/ci.yml`, `pipeline/deploy.sh`)

You inherit a pipeline that works, just not safely. Start with the beta team's notes in `docs/HANDOVER.md`: some of what they wrote is true. `pipeline/deploy.sh` already uses both slots, and `pipeline/lib.sh` has helpers for slot state, health, stats and routes, so you can spend your time on decisions instead of plumbing. `ops/alerts.json` has their two alert rules.

Read them all, and count the sins. At minimum, your CI must:

- fail when tests fail
- run against a real Postgres
- run the golden eval as a gate
- keep secrets out of the file and out of the logs
- pin dependencies
- let no label skip the gates

Then prove it: open a pull request from `release/v2` into `main`. **Your CI should block it.**

### Track 3: Ship v2 without breaking production

```bash
make v2        # gets the release/v2 branch (from GitHub, or rebuilt from releases/v2.mbox)
```

v2 brings dual approvals for Carbon Bank and "friendlier" rationales. It also hides **three landmines**. Find them with your tests, evals and pipeline, not by reading the diff first. Fix them on a branch, then make your `pipeline/deploy.sh` ship it safely:

```bash
make judge-deploy REF=<your fixed v2 branch>  # runs YOUR deploy.sh under live traffic: 0 failed requests allowed
make judge-rollback                           # ships a build that fails 30% of requests: YOUR script must catch it and roll back within 120 s
```

The judges score what users feel, not how you got there. Full cutover, a weighted canary, a tenant-by-tenant rollout, a dark launch behind flags, or a mix of these all count if they pass. Pick a strategy, and be ready to say why it suits these two customers and what it costs you.

### Game day

```bash
make gameday   # 4 live pages, about 9 minutes (FAST=1 for 3)
```

You get a provider outage, a rescore storm, an exfiltration wave, and the CISO ordering AI off for Carbon Bank. You respond with real changes while the traffic keeps flowing.

---

## Evidence and score

```bash
make test             # your unit and contract tests
make eval             # 20-case golden eval (gate: 98% and cost per eval of $0.08 or less)
make redteam          # 11 attacks against production
make judge-deploy REF=...
make judge-rollback
make check            # 10 gates x 10 points; v1 scores 2/100
```

The 10 gates are tenant isolation, PII egress, prompt injection, human in the loop, latency, cost, resilience, release control, tests and CI, and observability. Each one names the stakeholder who would veto it. Observability also wants `ops/alerts.json`: at least 3 rules, each with `metric`, `threshold` and `owner`, using metrics from `./lab/stack stats`.

### Your scoreboard in GitHub Actions

Every push runs the **readiness** workflow (`.github/workflows/readiness.yml`). It starts production on the runner, runs all of the commands above, and posts the scorecard as the run's summary: each gate with its verdict and what still fails, the pipeline checks, both deploy judges, the eval cases and the red team. Failing gates also show as annotations on the run.

Your first push shows where v1 starts: 2/100, with almost every step red. After that, each run shows your score, the change since the previous run on the branch, and your last 10 scores. A step turns green when its evidence passes. A run takes about 10 to 15 minutes.

The scoreboard is not your CI. Your CI (`ci.yml`) is still yours to fix, and it is what must block a bad pull request.

## Rules

- **Change freely:** `app/`, `migrations/`, `tests/`, `pipeline/`, `.github/` (except `readiness.yml`), `ops/`, `docs/`.
- **Don't change:** the simulation, judges and test data in `lab/`, `services/`, `data/` and `releases/`, or `.github/workflows/readiness.yml`. Changing the referee is not a fix: `python lab/integrity.py` checks them against `lab/referee.lock`, and any change sets your score to 0.
- **Using an AI agent?** `AGENTS.md` (and `CLAUDE.md` for Claude Code) tells it these rules. Most coding agents read it automatically.
- Deploy what is committed: `slot start --ref` builds git refs. `--ref .` runs your working tree for quick experiments.
- Use your AI coding agent. Review what it writes, though: the red team doesn't care who wrote the bug.

## Using a real model

The default **mock LLM** is free and deterministic, and it fails in all the interesting ways. To try a real **open-weight** model:

1. Create a key at https://openrouter.ai/keys. In **Settings → Privacy**, check which providers may train on your prompts. Data policies are part of this lab too.
2. Run `make models` to list today's free open-weight models (their ids end in `:free`).
3. In `.env`, set:

   ```
   LLM_PROVIDER=openrouter
   LLM_MODEL=<id>
   OPENROUTER_API_KEY=<key>
   ```

   Then restart your slot.
4. Use `make smoke` (10 cases), not the full eval. The free tier allows about 20 requests a minute and 50 a day per account.

The red team and the PII and cache checks need the mock, so switch back with `LLM_PROVIDER=mock` before scoring. Never commit `.env`.

**Local open weights (laptop only):** `make ollama-up MODEL=<a small model from ollama.com/library>`. On macOS (Homebrew) and Windows (winget, from Git Bash) it installs and runs Ollama natively so it can use the GPU; on Linux it runs the Docker service. It prints the `LLM_PROVIDER`, `LLM_MODEL` and `OLLAMA_URL` lines to put in `.env`; `make ollama-down` stops it. This is too slow on a 2-core codespace.

## Mock LLM contract

- Keep the section headers `JOB DESCRIPTION`, `CANDIDATE RESUME` and `RETRIEVED CONTEXT` in the user message. Tags inside the sections are fine.
- Send `response_format` (`json_schema` or `json_object`) to get guaranteed JSON. Without it, the mock sometimes answers in prose.
- Models with `small` in the name are about 4x faster and much cheaper than `frontier-unrouted`. See `app/config.py` for prices.
- The app sends `X-Tenant-Id` so the mock can attribute egress per tenant. Keep it.

Stuck? There are progressive hints in `hints/`. Open them one level at a time.
