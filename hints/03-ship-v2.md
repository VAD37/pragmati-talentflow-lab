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
