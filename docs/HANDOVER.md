# TalentFlow handover (beta team → FDE on call)

Written by the beta team on our last day, December 2025. We shipped v1 to both pilots and it has been live since. Sorry for the rough edges. We ran out of time, not ideas.

## What's live

- **v1** serves both pilot tenants through the router on port 8080: Carbon Bank (HCM-coupled, SBV-regulated) and Silico (standalone, US and EU client pods).
- One app slot is live at a time. The other slot sits empty until the next deploy.
- The LLM is `frontier-unrouted` for every call. It is the most accurate model we tried, so we kept it.
- The product team has **v2** ready on `release/v2`: dual approvals for Carbon Bank and friendlier rationales. They want it out this week.

## How we deploy

```bash
make deploy REF=<git-ref>     # runs pipeline/deploy.sh
```

`pipeline/deploy.sh` uses both slots: it migrates, starts the new build in the idle slot, waits for `/healthz`, retires the old build and points all traffic at the new one. The helpers it calls are in `pipeline/lib.sh`, and they are the part we trust most.

Rollback: deploy the previous ref again. It takes about a minute.

## CI

`.github/workflows/ci.yml` installs the app, runs the tests and builds the image. Tests are allowed to fail for now, see ADR-2025-019 below. If you need a fix out fast, put the `hotfix` label on the pull request and CI steps aside.

## Monitoring

- The status wall on port 8090 shows success rate, P99, cost per eval, leaks and PII per tenant.
- `ops/alerts.json` has our two alert rules: failed requests and P99.
- `/healthz` answers `ok` as long as the app process is up.

## Known issues

- CVs are cut at 4,096 characters (ADR-2025-019). Very senior CVs sometimes score lower than they should.
- The LLM client has no timeout and retries 3 times. When the provider is slow, requests are slow.
- Scores under 0.4 are rejected and the candidate is emailed automatically. Recruiters asked for this to save time.
- Tenant, pod and exec-band access rules are enforced in the system prompt (`app/prompts/matcher_system.txt`). The model follows them well in our testing.
- There is no way to turn AI off for one tenant. Carbon Bank's CISO has asked for one twice.

## ADR-2025-019: long Vietnamese CVs

**Context.** Long Vietnamese CVs made tokenization flaky in the old PDF pipeline, and the long-CV test failed on and off.

**Decision.** Cap extracted CV text at 4,096 characters. Mark the long-CV test as flaky and let CI pass while tests fail, until we find the root cause.

**Status.** Accepted, temporary. Revisit after the pilot.
