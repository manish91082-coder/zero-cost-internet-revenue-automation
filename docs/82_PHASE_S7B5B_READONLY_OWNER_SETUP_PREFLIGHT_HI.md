# Phase S7-B5B — read-only owner setup preflight and scheduler-path gap audit

**तिथि:** 30 नवम्बर 2026  
**Project:** ZCIRA-2026-11-13  
**स्थिति:** READ-ONLY PREFLIGHT COMPLETE / OWNER SETUP BLOCKED / NO LIVE SETTINGS CHANGED

## 1. उद्देश्य और सीमा

इस चरण में canonical repository की वास्तविक branch/ruleset स्थिति और पहले से locked S7-B5 design का read-only preflight किया गया। कोई branch, ruleset, GitHub App, secret, token, billing setting, cloud resource या workflow schedule create/modify/activate नहीं किया गया।

यह report केवल GitHub public repository metadata, read-only API responses, current workflow file, current policy/configuration और controlling Library source archive पर आधारित है। जहाँ API permission ने detail नहीं दी, वहाँ UNKNOWN/NOT_OBSERVED रखा गया है।

## 2. Canonical repository snapshot

Repository: manish91082-coder/zero-cost-internet-revenue-automation

- Visibility: **public**
- Default branch: main
- Archived: **false**
- Observed main HEAD: ef332afc3d7c12b506be5c814850a8868d70d5db
- Observed main tree: b81824cff9de9b17b581baa86e079b04394ce2e0
- Current branch list: केवल main
- main branch API: protected=false
- Repository rulesets API: [] (शून्य rulesets)
- evidence-ledger: **absent**
- GET /branches/main/protection: **403 Resource not accessible by integration**; detailed branch-protection payload independently verify नहीं हो सका।

अर्थात मुख्य branch protection अभी वास्तविक रूप से सक्रिय नहीं है। केवल branch-protection detail endpoint का 403 आना protection enabled होने का प्रमाण नहीं है। Branch-list response में protected=false और rulesets response में empty array निर्णायक observed facts हैं।

## 3. S7-B5 architecture readiness

| Requirement | Actual observation | Result |
|---|---|---|
| Exact canonical repository | Match | PASS |
| Default branch main | Match | PASS |
| Main owner/admin protection | protected=false | FAIL |
| Required active rulesets | 0 | FAIL |
| State branch | Absent | BLOCKED |
| Branch-protection detail | API 403 | UNKNOWN |
| Publisher App least-privilege install | Not verified | UNKNOWN |
| Dispatcher App least-privilege install | Not verified | UNKNOWN |
| Main bypass exclusion | Cannot verify without rulesets/App config | UNKNOWN |
| Ledger history immutability | No ledger/rulesets | BLOCKED |
| Owner approval for live bootstrap | Not supplied in this run | BLOCKED |

**Preflight verdict: BLOCKED_OWNER_SETUP.** S7-B5 code and FakeTransport acceptance do not imply that live repository controls are configured.

## 4. Locked owner-controlled setup sequence

The following remains an owner-controlled gate. Automation must not perform these steps without separate exact approval.

1. Owner creates evidence-ledger once, from the verified current main head.
2. Owner configures branch-creation restrictions so only repository admins can create branches.
3. Owner protects main: restrict updates, require PR and S7-A checks, block force-push and deletion. Publisher App is never a main bypass actor.
4. Owner configures the ledger update rule for the dedicated Publisher App only.
5. Owner adds a separate ledger-history rule blocking force-push and deletion, with no Publisher App bypass.
6. Publisher App is limited to this repository, Metadata read + Contents read/write only. No Workflows, Actions, Administration, Secrets, Deployments or OIDC permissions.
7. Dispatcher App is separate and trigger-only: Metadata read + Actions write; no Contents, Workflows, Administration or Secrets permission.
8. The first separately approved bootstrap must prune the inherited main tree and leave exactly state/manifest.v1.json at ledger HEAD. It must fetch back the complete tree and manifest bytes, verify exact SHA and preserve the parent snapshot.
9. Only after a separate approval may the first normal publisher transaction run.

A repository-wide Contents writer can still damage the ledger branch if compromised. Branch separation protects main only after the actual main ruleset is configured and verified; append-only history and reconciliation provide detection/recovery, not perfect ledger-write isolation.

## 5. Newly detected scheduler implementation gap

The S2-B architecture ADR calls for both a GitHub scheduled trigger and an independent Cloudflare Cron watchdog. The actual repository currently contains only .github/workflows/zcira-readonly-validation.yml, whose triggers are push:main and workflow_dispatch. It has **no schedule trigger**. The roster still records scheduled_swarm_runs=false.

Therefore the architecture has a scheduler design, but the GitHub periodic scheduler is not implemented and Cloudflare is not deployed. Current scheduled swarm executions remain **0**.

### Candidate design only; not activated

- GitHub Actions secondary periodic trigger: candidate cron 7,22,37,52 * * * * UTC (96 scheduled events/day), offset away from the start of the hour. It would run only a bounded deterministic/read-only dispatcher on main.
- Cloudflare Workers Free Cron watchdog: candidate */5 * * * * UTC (288 invocations/day), heartbeat/lease mirror and dispatch only.
- Both paths use a shared deterministic task-slot/idempotency key and the canonical writer lease. Maximum two parallel research workers; one evidence publisher.
- D1 remains non-authoritative. GitHub versioned ledger remains canonical.
- Cloudflare Worker never runs Python, LangGraph, model inference, source extraction or heavy processing.
- Cloudflare dispatch uses a separate Actions-write-only Dispatcher App; it cannot write repository content.
- A missed schedule causes bounded catch-up, not an unbounded queue drain. Duplicate triggers must collapse to one task slot.

GitHub documents standard hosted runners as free and unlimited for public repositories; ubuntu-24.04 is a standard public runner. GitHub Actions usage for standard public-repository runners is free. This establishes product-level runner eligibility, not a service-level uptime guarantee.

GitHub scheduled workflows have important limitations: minimum interval five minutes, default-branch-only execution, possible delays/dropped jobs under high load, and automatic schedule disablement after 60 days without repository activity in a public repository. A Cloudflare-triggered workflow_dispatch can provide a second trigger only while GitHub Actions and the target workflow remain available.

The two scheduler triggers do **not** create two independent compute providers: both ultimately require GitHub Actions standard runners. If GitHub Actions itself is unavailable, there is no separately verified free compute fallback. The correct state is DEGRADED_NO_FREE_COMPUTE, not a paid or unverified failover.

Official references:
- https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- https://docs.github.com/en/actions/concepts/billing-and-usage
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
- https://docs.github.com/en/actions/how-tos/troubleshoot-workflows
- https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows

## 6. Controlling source archive integrity correction

Two Library copies were materialized:

- /Revenue Automation Research/02_complete-research-hi.md
- /Zero-Cost Internet Revenue Automation/02_Source_complete-research-hi.md

Both are **1,402,707 bytes**, byte-for-byte identical, and produce this valid 64-character SHA-256:

c61be12a55385d0780a6a5bdf45f2fc22086be9edf6bbba96e78cfb0726d1e5e

Several earlier continuity entries recorded the same digest without its final e, leaving a 63-character string that is not a valid SHA-256 digest. This report corrects that transcription error. No source bytes changed.

The archive contains 20 embedded source parts. The controlling mission constitution and current repository registry remain authoritative for ZCIRA scope; historical headings/content in the archive do not reactivate other projects.

Source reconciliation remains unchanged:
- 219/219 category IDs across six explicit batches.
- Priority counts in the source summary: P1=3, P2=12, P3=24, P4=26, P5=55, B=81, M=18; total 219.
- Priority order P1/P2/P3/P4/P5/B/M unchanged.
- Category #24 remains B.
- A2.4-C: 8/8 shared lists, 168/168 entries, 213 explicit cross-reference edges.
- A2.5: 3,482 source occurrence slots, 315 repeated-name groups, 32 ambiguous identity groups; no identity merges.

## 7. Actual CI and runtime status

- Latest observed workflow run: **46219565939**, run #98, job **141211045261**, SUCCESS.
- Validated head: 9d174cdf1bb82effe172293f9fa4849acd4a7136.
- Result: 251 passed, 1 expected skip, 11 subtests passed, 0 failures; 47 hash-locked packages; pip check clean; three real LangGraph integration tests passed.
- Current main HEAD ef332afc3d7c12b506be5c814850a8868d70d5db is a documentation-only child of that validated head. No new code was introduced after the successful run in this preflight.
- The workflow is read-only CI, not the swarm runtime.

Actual status:
- Runtime research agents: 0.
- Scheduled swarm executions: 0.
- Live source requests: 0.
- Live Git Data writes: 0.
- Cloudflare Worker/Cron/D1 deployments: 0.
- GitHub Apps/secrets configured by this increment: 0.
- Spend: ₹0.
- Verified settled revenue: ₹0.

## 8. Decision and next action

**S7-B5B read-only preflight is complete but blocked by owner setup.** No live branch/ruleset/App/secret changes are authorized or performed. Continue with the owner-controlled setup gate only when exact approval is supplied. After the real settings are independently fetched and verified, proceed to the separately approved generation-zero ledger bootstrap. S8 scheduler workflow and Cloudflare deployment remain later gates; S9 unattended pilot has not started.

No commercial gate is promoted. No product build, listing, submission, outreach, account creation, KYC, terms acceptance, billing, deployment or spend occurred.


## 9. Exact-head validation after the S7-B5B preflight commit

- Preflight commit: 9e1edf957a1249caf5f663a3dc853ea0cc29cee5.
- GitHub Actions run: 46348208807 / run #99 / job 141615419803: **SUCCESS**.
- Exact run head: 9e1edf957a1249caf5f663a3dc853ea0cc29cee5.
- Runner: ubuntu-24.04; Python 3.12.3; LangGraph 1.2.22; 47 SHA-256-locked packages.
- pip check: No broken requirements found.
- Real LangGraph runtime integration: 3 passed.
- Full suite: **251 passed, 1 expected skip, 11 subtests passed; 0 failures**.
- This validates the updated publisher policy, read-only preflight record, continuity checkpoint and repository test suite. It does not configure or validate live branch rulesets, GitHub Apps, secrets, a ledger branch, a schedule trigger, Cloudflare or any deployment.
- Workflow URL: https://github.com/manish91082-coder/zero-cost-internet-revenue-automation/actions/runs/46348208807


## 10. S7-B5B deterministic read-only preflight evaluator

A pure Python evaluator was added in src/zcira_control/repository_preflight.py, with 13 new regression tests in tests/test_repository_preflight.py.

It consumes a normalized metadata snapshot only. It does not call GitHub or mutate anything. It verifies:
- Exact public repository identity and default branch.
- Exact two-branch inventory (main and evidence-ledger) and valid commit SHAs.
- Five required active rulesets, exact target/rule sets and exact bypass actor roles.
- Publisher App permission scope and explicit no-main-bypass rule.
- Dispatcher App Actions-only scope and no repository-content write.
- Exact, unexpired owner approval bound to the current main SHA.

The evaluator rejects secret/token/private-key material in snapshots. Missing or unclassified branches/rulesets, inactive rulesets, unexpected bypass actors, excess App permissions, wrong repository, stale/naive approval expiry and main-SHA mismatch fail closed.

A valid owner approval does not execute the bootstrap. It only changes the result to READY_FOR_SEPARATE_BOOTSTRAP_REVIEW. The evaluator always returns repository_write_authorized=false, bootstrap_executed=false and live_mutation_performed=false.

The current live repository observations are represented by a synthetic fixture in the tests and correctly produce BLOCKED. This is not a live API collector or live ruleset verification.

Exact-head CI for code commit e387a836baa5498dca3df1ff99a9a31a3554c935:
- Run 46348768796 / run #100 / job 141617195624: SUCCESS.
- 264 passed, 1 expected skip, 11 subtests passed, 0 failures.
- Python 3.12.3; LangGraph 1.2.22; 47 hash-locked packages; pip check clean; 3 real LangGraph integration tests passed.
- Decoded job logs inspected: no broken requirements found.

This is code/test acceptance only. Live repository configuration remains BLOCKED_OWNER_SETUP.


## 11. Exact-head validation after the evaluator policy metadata update

- Policy/continuity commit: 3e4482eb319a852c766f193d527b2045f2d74a87.
- GitHub Actions run: 46348928519 / run #101 / job 141617702707: **SUCCESS**.
- Exact run head: 3e4482eb319a852c766f193d527b2045f2d74a87.
- Result: **264 passed, 1 expected skip, 11 subtests passed, 0 failures**.
- Python 3.12.3; LangGraph 1.2.22; 47 hash-locked packages; pip check clean; 3 real LangGraph integration tests passed.
- Decoded job logs inspected.
- This validates the updated S7-B5 policy metadata and the complete repository test suite. It does not alter the live owner-setup blocker or authorize a ledger bootstrap.
- Workflow URL: https://github.com/manish91082-coder/zero-cost-internet-revenue-automation/actions/runs/46348928519
