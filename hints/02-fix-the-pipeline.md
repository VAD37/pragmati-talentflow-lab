# Hints: fix the pipeline

## Level 1: count the sins

In `.github/workflows/ci.yml` and `pipeline/deploy.sh`, look for:

- a test step that can never fail
- a secret in the file, and a step that prints it
- a label that skips everything
- unpinned Python and unpinned dependencies
- an image tagged `latest`
- no database, so the tests never really ran
- a deploy that stops production before the new version is up
- a migration with no way back
- `set -e` missing, so a failed step keeps going

## Level 2: the gates worth having

1. Run tests against a real Postgres. GitHub Actions has `services:`.
2. Start the mock LLM and the app inside CI, then run the gates:

   ```bash
   python lab/eval.py --url http://localhost:8001 --min-pass 0.98
   ```

3. Add an **N-1 compatibility check** on pull requests: apply the PR's migrations, start the base branch's code, and run `python lab/compat.py --url ...` against it. That is what tells you whether the old version survives your schema change mid-rollout.
4. Store secrets in repository **Secrets**, never in YAML, and never echo them.
5. Tag images with the commit SHA.

## Level 3: deploy.sh shape

```
set -euo pipefail
live = slot with traffic, idle = the other one
migrate (expand-only!)
start the new build in idle, wait for a deep health check
route a small share of ONE tenant to idle, wait, gate on `./lab/stack stats --slot idle --json`
widen in steps; Carbon Bank last
any failed gate -> route everything back to live, stop idle, exit 1
```

A gate needs enough traffic to mean something. 10% of one tenant for 10 seconds might be a single request.
