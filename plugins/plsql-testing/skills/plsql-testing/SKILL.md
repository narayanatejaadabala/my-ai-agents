---
name: plsql-testing
description: Generate, run, and consolidate utPLSQL unit tests for Oracle PL/SQL objects via a 3-phase agent pipeline (refactor analysis → test generation → run + results + coverage). Use when asked to unit-test or characterize a package/procedure/function, write AND run utPLSQL suites, handle COMMIT-proc test isolation or fixtures, get code coverage, or run /plsql-test. Full-pipeline sibling of the utplsql-unit-cases-generator skill (which only writes tests and never runs them).
---

# PL/SQL Testing (utPLSQL) — the full 3-phase pipeline

Turn a PL/SQL object into a maintained utPLSQL test suite. Three focused subagents run in
sequence — **refactor → test-gen → run** — with a **user gate between each**.

This is the framework behind the **`/plsql-test <target>`** command. Everything database-touching
is **python-oracledb only**: no SQLcl, no JDK, no Oracle client, no admin rights.

## Which skill do I want?

| You want | Use |
|----------|-----|
| The full job: refactor analysis → generate → compile + run + coverage + consolidated results | **this skill** (`/plsql-test`) |
| Just the test cases written — review/commit now, run later (or on another DB, or by CI) | the sibling **`utplsql-unit-cases-generator`** plugin |

Both write the same `test/` layout and follow the same authoring conventions, so a suite generated
by either is picked up unchanged by the other. They install separately — if the user asks for the
write-only flow and it isn't installed, say so rather than assuming the command exists.

## Routing
| Task | Read |
|------|------|
| What is utPLSQL — annotations, `ut.expect`, lifecycle, `--%throws` | `${CLAUDE_PLUGIN_ROOT}/references/basics.md` |
| Install utPLSQL; run a suite; coverage; troubleshooting connections | `${CLAUDE_PLUGIN_ROOT}/references/running.md` |
| Write a suite: fixtures, COMMIT-proc `--%rollback(manual)`, overloads, **meaningful test data**, characterization | `${CLAUDE_PLUGIN_ROOT}/references/authoring.md` |
| The 3-agent pipeline, `/plsql-test`, where tests/reports live, the per-repo config | `references/workflow.md` (this skill) |

## The pipeline (what `/plsql-test` orchestrates) — interactive & gated
`/plsql-test` is a **guided conversation**, not an autonomous run. It works on **one object at a
time** and asks before doing anything: **(0) which repo/directory → (1) which object → (2) verify
the connection + utPLSQL → (3) confirm the target database is disposable** — then runs the three
phases with a **confirmation gate** between each. All questions/approvals happen in the main
conversation (subagents can't prompt).

| Phase | Subagent | Does | Gate |
|-------|----------|------|------|
| ① | `plsql-refactor` | analyze object → findings + testability blockers (+ does it COMMIT?) → `test/reports/<T>.refactor.md`+`.json` | **user picks which diffs to apply; the command applies + compiles them** |
| ② | `plsql-test-gen` | generate the suite (characterizing current behavior) → `<repo>/test/suites/ut_<t>.pks/.pkb` (+ fixtures) | user reviews the created files before running |
| ③ | `plsql-test-runner` | compile (deps→object→suite) + run + JUnit/coverage → `test/reports/consolidated.md` | present consolidated results |

Each phase feeds the next (①'s JSON tells ② what's a finding vs a blocker and whether the unit
COMMITs; ②'s `-- VERIFY:` tags tell ③ which expected values to confirm). Run them in order; never
skip a gate.

## Core principles
- **Ask first, gate between phases.** Confirm repo and object up front; pause for approval before
  applying refactors and before running. Stay focused on the one chosen object.
- **Characterization-first.** Tests assert what the code does *today* (even quirks), so a later
  refactor that changes behavior goes red. A red test is a real signal, never silenced by editing
  the test.
- **Propose, then apply only what's approved.** Phase ① only *proposes* diffs; the command applies
  the subset the user approves and **compiles** them. Nothing touches `src/` without explicit OK.
- **Disposable database, auto-rollback.** Run against a **cloned PDB, a container, or a throwaway
  cloud instance** — never production. Suites use utPLSQL's `--%rollback(auto)` so fixtures leave
  no trace. COMMIT procs need explicit handling (`references/authoring.md`).
- **Guard rails, enforced.** The only DB writes are `CREATE OR REPLACE` of code objects + `INSERT`
  seed rows. No ad-hoc `DROP`/`TRUNCATE`/`DELETE`/`ALTER`/DDL — the backend blocks them. A
  dependency table missing from the repo is fetched **read-only** via `oracledb_runner.py describe`,
  never created.
- **Welcome the user.** `/plsql-test` opens with a short banner laying out all phases + the guard
  rails so the user has the full picture before anything runs.
- **Verify utPLSQL first.** Confirm `ut.version` to the user; if it's missing, point them at the
  one-time install (`references/running.md`) and re-verify — don't just stop, and don't install it
  silently mid-pipeline.
- **Visual results.** Phase ③ renders a charted report (pass-rate + coverage bars, per-test table,
  highlighted refactor suggestions), not a wall of text.

## Scripts (this plugin)
- `${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py` — `verify` / `compile` / `script` / `run` /
  `describe`. The whole pipeline's database access.
- `${CLAUDE_PLUGIN_ROOT}/scripts/install_utplsql.py` — one-time utPLSQL v3 install into a schema,
  python-only. Not part of the pipeline; run it deliberately when `verify` says it's missing.
