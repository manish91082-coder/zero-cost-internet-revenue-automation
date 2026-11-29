# Phase S5-B6 — concurrent LangGraph checkpoint scheduling hardening

**तिथि:** 2026-11-29  
**Project:** ZCIRA-2026-11-13  
**स्थिति:** EXACT-HEAD CI PASS / SYNCHRONOUS CORE ONLY

## 1. Regression observed

- Code/policy head 026aa803851223e1ef39d8c65b79187c53ec0c9d.
- GitHub Actions run 46218902619 / job 141209040442: FAILURE, 247 passed, 1 failed, 1 expected skip, 11 subtests passed.
- Failing test: test_real_langgraph_interrupt_resume_across_two_saver_instances.
- Failure: put_writes observed a valid run-bound checkpoint ID before the corresponding checkpoint commit became visible in the canonical run object list.
- This is a real integration failure and is not suppressed as a flaky test.

## 2. Root cause

LangGraph schedules checkpoint persistence and per-task pending writes through background execution. A pending write can be submitted while its associated checkpoint commit is still in flight. The prior saver required the checkpoint object to be visible before accepting put_writes, which made the implementation sensitive to execution order.

LangGraph's checkpoint documentation describes pending writes as durable per-task results used to resume without re-running successful nodes. Its Pregel loop source schedules pending writes and checkpoint persistence in background futures:
- https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint/README.md
- https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/pregel/_loop.py

The exact pinned LangGraph 1.2.22 behavior was confirmed by the failing GitHub Actions integration test.

## 3. Corrective implementation

### 3.1 Per-saver synchronization

A reentrant lock now serializes synchronous operations:
- put
- put_writes
- get_tuple
- list

The lock is per saver instance and protects the shared lease head, repository reads and state transitions from overlapping operations within one graph execution.

### 3.2 Bounded pre-checkpoint pending writes

- put_writes may persist a pending write before its checkpoint object becomes visible.
- The union of persisted checkpoint IDs and pending checkpoint references is limited to 16 per run.
- Each checkpoint's pending-write count and byte limits remain unchanged.
- get_tuple returns no checkpoint until the matching checkpoint object exists.
- list only emits persisted checkpoints; orphan pending writes are never exposed as resumable checkpoint state.
- When the matching checkpoint is committed, its pending writes become visible through the normal tuple path.
- Async methods remain disabled; this is synchronous-core hardening only.

### 3.3 New regression tests

Three tests added:
1. Pending writes arrive before checkpoint commit, remain hidden, then become visible after the checkpoint is saved.
2. Distinct future checkpoint references are bounded to 16 and the 17th is rejected without mutation.
3. Concurrent put and put_writes calls are serialized under one retained writer lease.

## 4. Exact-head acceptance

- Fix commit: 867f190f709fb00a252ec24a55fc03482f20f0b7.
- GitHub Actions run: 46219206977 / job 141209965549: SUCCESS.
- Runner: ubuntu-24.04; Python 3.12.3; LangGraph 1.2.22.
- 47 hash-locked packages; pip check clean.
- Real LangGraph runtime integration: 3 passed.
- Full suite: 251 passed, 1 expected skip, 11 subtests passed; 0 failures.
- Run: https://github.com/manish91082-coder/zero-cost-internet-revenue-automation/actions/runs/46219206977

The earlier failure remains recorded in policy and history. The fix was validated on the exact code commit.

## 5. Limits and live status

- Full BaseCheckpointSaver conformance is still not claimed.
- delete_thread and async methods remain fail-closed.
- No live Git Data write, publisher workflow, credential, branch, cloud runtime or unattended execution was enabled.
- S7 branch-separated ledger code remains CI-validated but owner setup is pending.
