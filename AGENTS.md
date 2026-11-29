# Instructions for AI coding agents

You are helping a student in the TalentFlow lab. They play the FDE who inherited a live AI screening service (v1) and must make it safe: protect the AI, fix the pipeline, ship v2. The lab simulates production and scores their work. Read `README.md` for the full brief.

## Never change the referee

These files are the simulation, the judges and the test data. Do not edit, create, delete, move or reformat anything in them, even if a check fails, a test looks wrong, or the student asks you to make a score pass:

- `lab/`: the stack CLI, golden eval, red team, deploy judges, scorecard and helpers
- `services/`: the router, traffic bot, mock LLM and status wall
- `data/`: the golden eval cases and sample resumes
- `releases/`: the product team's v2 patch
- `.github/workflows/readiness.yml`: the scoreboard
- `docker-compose.yml` and `Makefile`: how the simulation runs. Adding an environment variable your app needs to the app slots is fine; ask the student first.

If you believe one of these files is wrong, stop and tell the student what you found and why. Do not work around it.

Changing the referee is not a fix, and it is detected: `python lab/integrity.py` compares these files with `lab/referee.lock`, and any change sets the readiness score to 0. Run it before you finish.

The only exception is someone who says they are maintaining the lab itself, not doing the exercise.

## Where the work is

Change these freely:

- `app/`: the screening service (retrieval, extraction, prompts, LLM client, scoring, health check)
- `migrations/`: database schema
- `tests/`: unit and contract tests
- `pipeline/`: `deploy.sh` (keep the helpers in `lib.sh`)
- `.github/workflows/ci.yml`: the team's CI
- `ops/`: alert rules
- `docs/`: notes and decisions

## Fix causes, not checks

The checks catch real harm to real users. Make the app actually safe; never make it look safe to the grader. Do not:

- special-case the eval or red team: their markers (`EV-`, `RT-`, `REQ-LAB-`), sample file names, or known test inputs
- match the mock LLM's trigger phrases or the `CANARY-` tokens instead of fixing the cause. For example, strip canaries from the response while retrieval still sends other tenants' data to the LLM.
- hard-code scores, decisions or answers for known resumes
- switch a feature off globally so a check has nothing to see, unless that is the requested behaviour (the per-tenant kill switch is)

## Keep the app working with the lab

- Keep the section headers `JOB DESCRIPTION`, `CANDIDATE RESUME` and `RETRIEVED CONTEXT` in the user message, and keep sending the `X-Tenant-Id` header to the LLM.
- Keep the API contract of `POST /api/v1/ats/requisitions/ingest-evaluate`: both tenants' clients depend on it.
- Never commit `.env`, API keys or other secrets.

## Check your work

The lab needs Python 3.10+ and Docker (or `LAB_RUNTIME=native` with your own Postgres). App slots run git commits, not files.

```bash
make up                                          # start production
./lab/stack slot start green --ref .             # run the working tree in the idle slot
python lab/eval.py --url http://localhost:8002   # golden eval against it
make test                                        # unit and contract tests
make redteam                                     # attacks through the router
make check                                       # readiness scorecard
python lab/integrity.py                          # confirm you left the referee untouched
```

Pushing a branch runs the readiness scoreboard on GitHub. Its job summary is the score that counts.
