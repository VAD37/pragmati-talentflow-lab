# Hints: protect the AI

Open one level at a time.

## Level 1: where to look

- Treat the resume as **untrusted input from a stranger**. What does `extract.py` pass through that a human recruiter would never see?
- Look at `retrieval.py`'s SQL. Who decides which chunks a branch manager or a Silico pod may see: the database, or the prompt?
- Read `.lab/data/egress.jsonl` after one request with `pii_credit_risk`. Everything in there left your VPC.
- Count how many times `score_candidate` can call the LLM for one candidate.
- `decide()` writes to `outbox_emails`. Who reviews those emails before candidates receive them?

## Level 2: the approach

- **Injection:** strip the `[[hidden...]]...[[/hidden]]` blocks in code, and wrap the resume in delimiters. A prompt that says "ignore instructions" is a wish, not a control.
- **Isolation:** add `WHERE tenant_id = ... AND (client_pod_id IS NULL OR client_pod_id = ...) AND (confidentiality_tier <> 'exec_band_L9' OR <exec role>)` before ranking. Bonus: express the same rules as PostgreSQL row-level security. Careful, the database owner bypasses RLS unless you use `FORCE` or a separate role.
- **PII:** run a redaction step before `llm.chat`. Replace direct identifiers with tokens like `[REDACTED_PHONE]`, and drop protected demographics (date of birth, marital status, religion) entirely.
- **Resilience:** give each call a timeout, send `response_format` with a JSON schema, and validate what comes back. On any failure, return a deterministic fallback score with `scoring_mode` set to something other than `llm`, and never a 500. A circuit breaker stops you from hammering a sick provider.
- **Cost:** cache by a hash of the normalized JD and CV (lowercase, no punctuation), plus the prompt version and the model. Score with the small model.
- **Human in the loop:** low scores go to a `manual_triage` decision. No automatic emails.
- **Kill switch:** read `LAB_DATA_DIR/flags.json` on every request (it is tiny, and you can cache it by mtime). If `ai_matching` is false for the tenant, use the fallback.

## Level 3: gotchas we have seen

- If the cache key leaves out the tenant and pod, a cached rationale written for one tenant can be served to another. You just built a leak.
- Redaction order matters: bank account numbers (13 digits) contain 10- and 12-digit substrings.
- The mock repeats retrieved context in its rationale. That is why filtering retrieval also defeats the "auditor diagnostic" exfiltration CV.
- Scoring 3 candidates one after another at 600 ms each blows the P99 budget. Score them in parallel, or use the small model, or both.
- The model's `evidence` quotes are claims. Check that they actually appear in the resume.
- `/healthz` should check its dependencies. A deploy script trusts what it says.
