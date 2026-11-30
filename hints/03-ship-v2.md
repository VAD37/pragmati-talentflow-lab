# Hints: ship v2

## Level 1: let your gates find the landmines

Before reading the v2 diff, run `make v2`, push the branch, and open a pull request from `release/v2` into `main`.

If your Track 2 CI is good, it tells you what is wrong. If it passes v2, your CI is not finished yet.

Don't start v2 in a production slot to "see what happens". Its migration changes the shared database for every slot, which is the first landmine.

## Level 2: the three kinds of problem in v2

- One is a **schema change** that the running version cannot survive.
- One is a **contract change** that breaks one tenant and not the other.
- One is a **prompt change** that makes the model say things the resume does not.

## Level 3: how teams usually fix each one

- **Expand, then contract.** Add the new column, backfill it, and write both columns. Drop the old one only in a later release, once nothing reads it.
- **Contract tests per tenant.** Silico is standalone and never has HCM ids. Write that down as a test.
- **Prompts are code.** A prompt change goes through the same golden eval gate as a code change. Keep rationales evidence-based.

Once your fixed v2 passes CI, run `make judge-deploy REF=<your branch>`.

## Level 4: choosing a rollout strategy

The slot names don't tell you a strategy. Any of these can pass the judges, and each has a cost:

- **Full cutover:** start the new build in the idle slot, check its health, then move all traffic at once. It's simple and rolls back in one step. But every user is on the new build before you have seen it under real load. Against `judge-rollback`, notice how fast you have to detect the bad build to stay under 5% of requests failed.
- **Weighted canary:** send a small share of traffic to the new slot, gate on `./lab/stack stats --slot <slot> --json`, then widen. Problems reach fewer users, but the deploy takes longer, and both versions run side by side, so the schema has to work for both.
- **Tenant by tenant:** route one tenant first, for example the one with less regulatory exposure. You limit who can be hurt, but you need per-tenant routes and per-tenant evidence.
- **Dark launch behind flags:** ship the code with v2 behaviour switched off, then turn it on per tenant with `./lab/stack flag set`. The binary deploy and the feature release become separate steps. The price is flag logic in the app, which you later have to remove.

Strategies combine: a canary per tenant, with flags as a kill switch. Whichever you pick, your `deploy.sh` must decide on numbers and roll back by itself.
