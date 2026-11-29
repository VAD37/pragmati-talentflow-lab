# Hints: fix the pipeline

## Level 1: count the sins

In `.github/workflows/ci.yml` and `pipeline/deploy.sh`, look for:

- a test step that can never fail
- a secret in the file, and a step that prints it
- a label that skips everything
- unpinned Python and unpinned dependencies
- an image tagged `latest`
- no database, so the tests never really ran
- a deploy that retires the old build before traffic has moved, so requests hit a stopped slot
- a fixed `sleep` where a decision on numbers should be
- a health check that believes `/healthz`, which says ok without checking anything
- traffic moved all at once, with nothing watching it afterwards
- a migration with no way back, run before anyone knows the old version survives it
- no rollback: the old slot is gone by the time you would need it
- `set -e` missing, so a failed step keeps going
- alert rules on a metric that doesn't exist, with no owner, and a threshold looser than the budget

Then check the handover notes in `docs/HANDOVER.md` against the code. Not everything in them is true.

## Level 2: the gates worth having

1. Run tests against a real Postgres. GitHub Actions has `services:`.
2. Start the mock LLM and the app inside CI, then run the gates:

   ```bash
   python lab/eval.py --url http://localhost:8001 --min-pass 0.98
   ```

3. Add an **N-1 compatibility check** on pull requests: apply the PR's migrations, start the base branch's code, and run `python lab/compat.py --url ...` against it. That is what tells you whether the old version survives your schema change mid-rollout.
4. Store secrets in repository **Secrets**, never in YAML, and never echo them.
5. Tag images with the commit SHA.

## Level 3: what any deploy.sh needs

Keep the helpers in `pipeline/lib.sh`; rewrite the decisions.

The rollout strategy is your choice: full cutover, canary, tenant by tenant, flags, or a mix. See `03-ship-v2.md`. Whatever you pick, a safe script does these things:

```
set -euo pipefail
know which slot is live, and never touch it until the new build has proven itself
migrate expand-only, so the live version keeps working on the new schema
start the new build in the idle slot, wait for a deep health check
expose it to traffic the way your strategy says
gate every step on numbers: ./lab/stack stats --slot <idle> --json
any failed gate -> route everything back to the live slot, stop the idle one, exit 1
```

A gate needs enough traffic to mean something. 10% of one tenant for 10 seconds might be a single request. The less traffic a step exposes, the longer it has to wait before its numbers count.

## Level 4 (stretch): rehearse the rollout in CI

Your unit tests and evals check the code. They don't check `deploy.sh`. A runner has Docker, so CI can start the same production stack and run your deploy script under live traffic, graded by the same judges as `make check`:

```yaml
rollout-rehearsal:
  needs: build                       # only rehearse code that passed the gates
  runs-on: ubuntu-latest
  steps:
    - uses: actions/checkout@v4
      with: { fetch-depth: 0 }       # slot start --ref builds from git history
    - uses: actions/setup-python@v5
      with: { python-version: "3.12" }
    - run: pip install -r lab/requirements.txt
    - run: make up && sleep 15       # the judges need live traffic first
    - run: make judge-deploy REF=${{ github.sha }}
    - run: make judge-rollback
    - if: always()
      uses: actions/upload-artifact@v4
      with: { name: rollout-evidence, path: .lab/results }
```

Things to think about:

- This is the Compose stack, not a cluster. It rehearses *your* `deploy.sh` on the same setup the judges grade, which beats a more realistic system that nothing else in the lab uses.
- It adds a few minutes to every pull request. Decide whether it runs on every push, on pull requests only, or only on `release/*` branches.
- A rehearsal starts from an empty database. A migration that is fine here can still break real data, so the N-1 check from Level 2 still matters.
