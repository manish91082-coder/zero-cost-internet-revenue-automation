# Phase S7-B5A2 — inherited main-tree pruning for the data-only ledger

**तिथि:** 2026-11-29  
**Project:** ZCIRA-2026-11-13  
**स्थिति:** CODE CI PASS / OWNER SETUP HOLD / NO LIVE LEDGER BRANCH OR WRITE

## 1. Canonical preflight

- Canonical repository: manish91082-coder/zero-cost-internet-revenue-automation.
- Preflight main HEAD: 86c2557a265be74cf11f89f50d635e796a056a4d.
- Code implementation commit: 73b4be10c6581ac0379c5fa429bc8383882cc952.
- Re-read: PROJECT_CONTINUITY.md, architecture ADR docs/45, roster contract docs/42, machine-readable roster, mission constitution/registry/isolation policy, reports docs/74–78, state manifest/README and controlling Library source archive.
- Source archive duplicates at /Revenue Automation Research/02_complete-research-hi.md and /Zero-Cost Internet Revenue Automation/02_Source_complete-research-hi.md were materialized and compared byte-for-byte. Both are 1,402,707 bytes; SHA-256 c61be12a55385d0780a6a5bdf45f2fc22086be9edf6bbba96e78cfb0726d1e5; byte comparison equal.
- Historical source archive contains prior revenue-research material, but the ZCIRA constitution explicitly isolates this mission from the ₹10 Cr, ₹1,000/day, crypto/trading and other projects. No historical target was reactivated.
- Source IDs and order unchanged: 219/219 category IDs, six explicit batches; 8/8 shared lists, 168/168 entries, 213 cross-reference edges; 3,482 occurrence slots, 315 repeated-name groups, 32 ambiguous identity groups; no identity merge. P1/P2/P3/P4/P5/B/M and Category #24=B remain locked.

## 2. Newly identified defect in the prior branch-bootstrap assumption

Creating evidence-ledger from the current main commit copies the complete main tree. The earlier bootstrap code replaced only state/manifest.v1.json, so the resulting ledger HEAD would still contain trusted source code, workflows, config and documentation. That contradicted the stated data-only ledger contract.

This was identified by reading the exact bootstrap implementation and the repository tree before any owner setup or live branch creation.

## 3. Corrective implementation

### 3.1 Complete tree inspection

GitHubGitDataStore.list_tree_entries() now:
- Reads the exact evidence-ledger commit and its tree.
- Requests a recursive Git tree.
- Requires an explicit truncated=false response.
- Rejects missing/incomplete tree metadata, malformed or duplicate paths, non-canonical paths, unsupported entry types/modes and more than 10,000 entries.
- Preserves exact mode/type/SHA metadata for each leaf entry.

### 3.2 One-time generation-zero pruning

GitHubGitDataStore.bootstrap_state_tree() now:
- Accepts only a single state/manifest.v1.json file as the new tree payload.
- Requires the expected evidence-ledger HEAD to remain unchanged.
- Requires the inherited manifest to exist as a regular file.
- Allows only the known state/README.md documentation file in addition to the legacy manifest under state/.
- Rejects any pre-existing content-addressed state/evidence object and any unknown state/** or evidence/** path.
- Deletes inherited non-state paths in the same compare-and-swap commit using Git Trees API entries with sha=null.
- Re-reads the resulting tree and requires exactly state/manifest.v1.json at HEAD.
- Fetches the manifest back byte-for-byte; the existing reader recomputes and checks its Git blob SHA.
- Preserves the original main commit as the parent. It never changes main and never creates the evidence-ledger branch.

The GitHub REST documentation confirms that sha=null deletes an existing path in a Git tree update and that recursive tree responses expose a truncated flag. If the tree is incomplete, bootstrap fails closed. Source: https://docs.github.com/en/rest/git/trees

### 3.3 StateRepository contract

StateRepository.bootstrap_empty_ledger() now requires the store's explicit bootstrap_state_tree operation. It no longer falls back to a manifest-only commit. A store that cannot prove and prune the inherited tree is rejected.

### 3.4 Regression tests

Six new tests:
1. Fake Git Data bootstrap prunes inherited source/config/workflow/documentation files and fetches back a one-file data-only HEAD.
2. Existing content-addressed state objects block bootstrap before any blob write.
3. Unknown state paths block bootstrap.
4. Truncated recursive tree blocks bootstrap.
5. FakeDurableStore bootstrap prunes inherited code paths while preserving the immutable parent snapshot.
6. Existing state object blocks FakeDurableStore bootstrap without mutation.

## 4. Exact-head acceptance

- Commit: 73b4be10c6581ac0379c5fa429bc8383882cc952.
- GitHub Actions run: 46218686164; job: 141208407476; SUCCESS.
- Runner: ubuntu-24.04; Python 3.12.3; LangGraph 1.2.22.
- 47 hash-locked packages; pip check: No broken requirements found.
- Real LangGraph runtime integration: 3 passed.
- Full pytest: 248 passed, 1 expected skip, 11 subtests passed; 0 failures.
- Run link: https://github.com/manish91082-coder/zero-cost-internet-revenue-automation/actions/runs/46218686164

This validates the deterministic code and FakeTransport/FakeDurableStore contract only. It does not validate a live Git Data write, live branch rulesets or a production publisher.

## 5. Security residual and limitations

Branch separation prevents the Publisher App from directly changing main only if the owner configures and verifies the planned main ruleset and never grants the App a main bypass.

It does not provide perfect ledger-write isolation:
- GitHub Contents write is repository-wide.
- The public-Free design has no verified path-level push restriction.
- A compromised Publisher App could append a destructive or malformed commit to evidence-ledger.
- The separate no-force-push/no-branch-deletion controls and append-only history support detection and recovery, but do not prevent every malicious data commit.
- The ledger's historical parent chain contains main code. No evidence-ledger commit or file may ever be checked out or executed as code; all ledger content remains untrusted data.

No live branch or credential was created in this increment.

## 6. Actual repository and runtime status

- main: present; protected=false at last observed repository metadata read.
- evidence-ledger: absent.
- Repository rulesets: 0.
- Publisher/Dispatcher Apps and secrets: not created/configured by this increment.
- Publisher workflow: disabled.
- Live Git Data writes: 0.
- Live source requests: 0.
- Cloudflare deployment: 0.
- Scheduled swarm executions: 0.
- Spend: ₹0.
- Verified settled revenue: ₹0.
- S6-B2 egress remains HOLD; S8 undeployed; S9 not started.

## 7. Next sequential action

Continue repository-only engineering and read-only owner-setup preflight. The owner must create the ledger branch and configure rulesets under separate exact approval. After that, a separately approved bootstrap run may prune the inherited tree and verify the one-file HEAD. No App installation, secret placement, live publisher write, billing, cloud deployment or external action is implied by this code CI PASS.
