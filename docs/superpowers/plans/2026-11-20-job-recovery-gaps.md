# Job Recovery Gaps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finalize expired recovery jobs with partial evidence and keep completed devices out of the active recovery cards.

**Architecture:** Keep job-level recovery decisions in `frontend/server.py`. Treat an existing `needs_manual_resume` state as a manual gap during the persisted recovery scan; finalize only after the configured duration plus grace period and only when durable device evidence exists. Add a frontend-only `activeTaskDevicesForRun` projection so reports and aggregate progress continue to see all devices while the active monitor shows only actionable devices.

**Tech Stack:** Python `unittest`/`pytest`, TypeScript, Vite SSR tests, existing persisted job/report JSON contracts.

---

### Task 1: Add the backend regression tests

**Files:**
- Modify: `frontend/tests/test_server.py` near `JobDurationTests` and `ResumeSchedulerTests`

- [ ] **Step 1: Write the failing test for expired manual recovery.** Build a temporary job with a manual recovery config, one completed report, one `needs_manual_resume` report/checkpoint, an old `startedAt`, no process, and no claims. Call `server._maybe_dispatch_persisted_recovery(job)` and assert `job["status"] == "completed_with_gaps"`, `job["finishedAt"]` is set, and `job["exitCode"] == 1`.

- [ ] **Step 2: Write the failing test for an in-window manual recovery.** Reuse the fixture with a current `startedAt`, call the same dispatcher, assert the status remains `needs_manual_resume`, and assert `_launch_job_cli` was not called.

- [ ] **Step 3: Run only these tests and verify the expected RED failure.**

Run: `python -m pytest frontend/tests/test_server.py -k "expired_manual_recovery or in_window_manual_recovery" -q`

Expected: the new tests fail because the dispatcher returns before classifying `needs_manual_resume`.

### Task 2: Implement the backend state classification

**Files:**
- Modify: `frontend/server.py` in `_dispatch_persisted_recovery_once`

- [ ] **Step 1: Remove the unconditional manual-mode early return for a scan that may need finalization.** Keep explicit Resume requests eligible regardless of the persisted mode, but let the function inspect durable states when there is no automatic launch permission.

- [ ] **Step 2: Classify existing non-requested `needs_manual_resume` states as `manual_required` after live-claim checks.** Do not add them to `candidates`; explicit requests still follow the existing manual recovery candidate path.

- [ ] **Step 3: Guard the duration-based finalization with durable evidence.** Require at least one report or checkpoint before setting `completed_with_gaps`; preserve `finishedAt`, `exitCode`, evidence, and the existing audit event. Leave in-window jobs at `needs_manual_resume`.

- [ ] **Step 4: Run the two new tests and verify GREEN.**

Run: `python -m pytest frontend/tests/test_server.py -k "expired_manual_recovery or in_window_manual_recovery" -q`

Expected: both tests pass with no launch call.

### Task 3: Add the frontend active-device projection

**Files:**
- Modify: `frontend/src/lib/runs.ts`
- Modify: `frontend/src/pages/runs.tsx`
- Modify: `frontend/src/pages/pages.tsx`
- Modify: `frontend/tests/lib_helpers.test.mjs`

- [ ] **Step 1: Write the failing helper test.** Create a run with one `passed` report and one `needs_manual_resume` report, assert `activeTaskDevicesForRun` returns only the latter, and assert `runProgress` still averages both device progress values.

- [ ] **Step 2: Run the focused frontend test and verify RED.**

Run: `npm test -- --test-name-pattern="active task devices"`

Expected: the test fails because the helper is not exported.

- [ ] **Step 3: Implement `activeTaskDevicesForRun`.** Export a small helper that calls `taskDevicesForRun` and filters device rows whose task status is terminal and whose `canResume`/`canEnd` flags are false.

- [ ] **Step 4: Use the helper only in active monitors.** Keep `taskDevicesForRun` in `runProgress` and report detail; use the new helper for the active device card grid in `runs.tsx` and `pages.tsx`.

- [ ] **Step 5: Run the focused frontend test and verify GREEN.**

Run: `npm test -- --test-name-pattern="active task devices"`

Expected: the helper test passes.

### Task 4: Full verification and review

**Files:**
- Review: all files changed by Tasks 1–3

- [ ] **Step 1: Run the backend test suite.**

Run: `python -m pytest frontend/tests/test_server.py -q`

- [ ] **Step 2: Run the frontend test suite and build.**

Run: `npm test`

Run: `npm run build`

- [ ] **Step 3: Inspect the diff and confirm the existing `core/fastbot_trace.py` change is not included.**

Run: `git status --short; git diff --stat; git diff -- frontend/server.py frontend/src/lib/runs.ts frontend/src/pages/runs.tsx frontend/src/pages/pages.tsx frontend/tests/test_server.py frontend/tests/lib_helpers.test.mjs`

- [ ] **Step 4: Commit the implementation.**

Run: `git add frontend/server.py frontend/src/lib/runs.ts frontend/src/pages/runs.tsx frontend/src/pages/pages.tsx frontend/tests/test_server.py frontend/tests/lib_helpers.test.mjs && git commit -m "fix(console): finalize expired recovery gaps"`
