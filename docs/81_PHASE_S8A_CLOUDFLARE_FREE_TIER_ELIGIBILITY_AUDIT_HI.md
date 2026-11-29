# Phase S8-A — Cloudflare Workers Free Cron + D1 product-level eligibility audit

**तिथि:** 2026-11-29  
**Project:** ZCIRA-2026-11-13  
**स्थिति:** PRODUCT-LEVEL FREE LIMITS VERIFIED / ACCOUNT-LEVEL BILLING UNKNOWN / NOT DEPLOYED

## 1. निष्कर्ष

Cloudflare Workers Free Cron और D1 के documented product-level free limits हमारे lightweight heartbeat/dispatcher design के लिए पर्याप्त दिखते हैं। लेकिन actual Cloudflare account, plan, payment-method requirement, billing status और उपलब्ध Cron slots inspect नहीं किए गए। इसलिए overall ₹0 eligibility अभी PASS नहीं है; इसे HOLD रखा गया है।

किसी account, Worker, Cron Trigger, D1 database, secret, billing configuration या deployment को create/activate नहीं किया गया।

## 2. Officially documented limits

### Workers Free

| Metric | Documented Free limit | ZCIRA design |
|---|---:|---:|
| Requests | 100,000/day | 288 scheduled invocations/day |
| CPU per Cron Trigger | 10 ms | Strictly below 10 ms |
| Memory | 128 MB | Lightweight handler only |
| Subrequests | 50/request | Planned 1 GitHub API request |
| Cron Triggers/account | 5 | 1 |
| Worker size | 64 MiB | Minimal script |

Cloudflare documents 10 ms CPU for Cron Trigger invocations, not only HTTP requests. The Worker cannot host agent inference, heavy Python, source extraction or large payload processing.

Source: https://developers.cloudflare.com/workers/platform/limits/

### D1 Free

| Metric | Documented Free limit |
|---|---:|
| Rows read | 5,000,000/day |
| Rows written | 100,000/day |
| Total account storage | 5 GB |
| Per database | 500 MB |
| Databases/account | 10 |
| Queries per Worker invocation | 50 |
| Time Travel | 7 days |
| D1 data egress | No charge |

D1 is single-threaded per database. It is suitable here only as a small mirror, not the canonical queue, checkpoint store or audit ledger.

Sources:
- https://developers.cloudflare.com/d1/platform/pricing/
- https://developers.cloudflare.com/d1/platform/limits/
- https://developers.cloudflare.com/d1/reference/faq/

The D1 FAQ states that Workers Free includes D1, and that exceeding daily read/write limits returns errors. Removing those limits requires upgrading to Workers Paid. ZCIRA must not upgrade.

## 3. Minimal proposed schedule and usage estimate

One Worker, one Cron Trigger and one D1 database are sufficient for the candidate design.

- Cron expression: */5 * * * *
- Time zone: UTC
- Scheduled invocations: 288/day
- One heartbeat/lease mirror row upsert per invocation.
- At most two indexed D1 rows read per invocation.
- D1 remains non-authoritative; GitHub versioned state is canonical.

Estimated usage, not measured:

| Resource | Estimated daily use | Free limit | Estimated quota use |
|---|---:|---:|---:|
| Cron invocations | 288 | 5 triggers/account | 1 trigger planned |
| Worker requests, if Cron is counted | 288 | 100,000/day | 0.288% |
| D1 rows read | 576 | 5,000,000/day | 0.01152% |
| D1 rows written | 576 conservative | 100,000/day | 0.576% |

These estimates assume indexed point lookups, one batch containing two statements, and two rows written per upsert to conservatively account for index maintenance. Actual CPU, request accounting and D1 row usage have not been measured. Cloudflare documents that D1 batches count as one query against the per-invocation query limit, and indexed writes can add at least one extra row write.

A 10 ms Cron CPU ceiling is tight. JWT signing, D1 query execution and result serialization must be measured on the actual Free runtime before activation. The Cloudflare documentation says D1 operations and serialization execute within Workers CPU/memory limits.

## 4. Strict ₹0 billing decision

The product-level Free quotas are documented, but account-level eligibility is UNKNOWN:
- Cloudflare account existence and access: not inspected.
- Actual plan (Workers Free vs Workers Paid): UNKNOWN.
- Whether a payment method is required: UNKNOWN.
- Payment method on file: UNKNOWN.
- Available Cron Trigger slots: UNKNOWN.
- Terms reviewed/accepted: no.

Cloudflare's spending-limit feature is not a substitute for a ₹0 gate: the documentation says it is not an exact maximum bill and excludes the monthly subscription fee.

Source: https://developers.cloudflare.com/workers/platform/spend-management/

If account verification shows a payment method is required, the account is on a paid plan, or terms create an unacceptable obligation, mark Cloudflare ineligible and do not activate it. No trial credits, paid fallback, automatic upgrade or wallet top-up is permitted.

## 5. Scheduler independence and failure behavior

| Failure | Required behavior |
|---|---|
| Cloudflare Worker unavailable | GitHub Actions scheduled path continues |
| D1 unavailable/quota exhausted | Open D1 mirror circuit; GitHub state remains authoritative |
| Workers CPU/request quota exhausted | Open Cloudflare circuit; no paid fallback |
| GitHub API 403/429 | Respect block/Retry-After; no bypass or identity rotation |
| GitHub Actions unavailable | DEGRADED_NO_FREE_COMPUTE; no unverified alternate runtime |
| No approved free model | BLOCKED_NO_FREE_MODEL; deterministic tasks only |

The two scheduler paths are independent triggers, but both dispatch to GitHub Actions standard runners. Cloudflare Worker is not an alternative Python/inference runtime. A GitHub Actions platform outage still leaves no verified free compute fallback.

Cloudflare Cron triggers execute on UTC. Configuration changes can take up to 15 minutes to propagate, and past Cron events may take up to 30 minutes to appear in the dashboard. These are operational observability/propagation limits, not an uptime guarantee.

Source: https://developers.cloudflare.com/workers/configuration/cron-triggers/

## 6. Acceptance gates before any deployment

1. Owner verifies the actual account is Workers Free, not Workers Paid.
2. Owner verifies payment-method requirements and terms; any unacceptable obligation means ineligible.
3. Verify one Cron Trigger slot is available within the account-wide limit of five.
4. Benchmark scheduled() CPU below 10 ms, including JWT signing and D1 operations.
5. Prove no paid overage, trial-credit dependency or automatic upgrade.
6. Test D1 quota errors without upgrading and prove D1 failure cannot corrupt canonical GitHub state.
7. Dispatcher credential must be Actions:write only, with no Contents, Workflows or Administration permission.
8. Test Worker outage, D1 outage, 403, 429, quota exhaustion, duplicate dispatch, stale lease and GitHub Actions outage.
9. Prove GitHub Actions schedule continues when Cloudflare/D1 are unavailable.
10. Obtain separate exact owner approval before deployment.

## 7. Actual status

- Workers Free product-level limits: verified from official docs.
- D1 Free product-level limits: verified from official docs.
- GitHub standard runners on this public repository: documented free independently.
- Account-level no-payment-method eligibility: UNKNOWN.
- Worker deployed: No.
- Cron configured: No.
- D1 database created: No.
- Dispatcher App/secret configured: No.
- Live health/failover tests: No.
- Spend: ₹0.
- Verified settled revenue: ₹0.

This audit does not authorize activation. S8 remains a design candidate until account-level eligibility and owner approval pass.


## 8. Repository policy validation

The S8-A machine-readable policy and report commit 0804b831752b7d1595a4cd8d4250d73ef828f870 passed GitHub Actions run 46219441942 / job 141210685076: SUCCESS; Python 3.12.3; LangGraph 1.2.22; 47 hash-locked packages; pip check clean; 3 runtime integration tests; 251 passed, 1 expected skip, 11 subtests passed; 0 failures.

This validates repository policy/schema consistency only. It is not a Cloudflare account or deployment test.


## 9. Exact-head validation after conservative D1 write-amplification correction

- Policy/report head: 9d174cdf1bb82effe172293f9fa4849acd4a7136.
- GitHub Actions run: 46219565939 / job 141211045261: SUCCESS.
- Python 3.12.3; LangGraph 1.2.22; 47 hash-locked packages; pip check clean; 3 runtime integration tests passed.
- Full suite: 251 passed, 1 expected skip, 11 subtests passed; 0 failures.
- This validates the machine-readable policy and documentation update only. No Cloudflare account, Worker, Cron Trigger, D1 database, secret or deployment was accessed or created.
