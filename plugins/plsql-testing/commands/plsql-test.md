---
description: Interactive, gated 3-phase utPLSQL pipeline for ONE PL/SQL object — refactor analysis → generate tests → run + coverage
argument-hint: <object-name>
---

Drive an **interactive, gated** utPLSQL workflow for **one** PL/SQL object: `$ARGUMENTS`

This is a guided conversation, NOT an autonomous run: ask each question below, **wait for the
answer**, and **stop at every confirmation gate** before doing anything. Read the skill once first:
`${CLAUDE_PLUGIN_ROOT}/skills/plsql-testing/SKILL.md`.

Golden rules: **one object at a time** (keeps it fast and focused — never wander the codebase);
**never skip a gate**; **disposable database only**; the only DB writes are compiling
`CREATE OR REPLACE` objects + the suite and seeding `INSERT` test rows — **no
drop/truncate/delete/ad-hoc DDL** (the backend blocks it). Each subagent does one focused job and
returns — all questions/approvals happen here in the main conversation (subagents can't ask).

Everything database-touching is **python-oracledb only** — no SQLcl, no JDK, no Oracle client.

---

## First — show the welcome & orient the user
Before asking anything, print this welcome so the user knows the whole plan up front. Fill in the
object name if `$ARGUMENTS` has one. Keep the box; adapt the wording.

```
╔══════════════════════════════════════════════════════════════════════╗
║   🧪  PL/SQL Testing  ·  utPLSQL pipeline                              ║
╚══════════════════════════════════════════════════════════════════════╝

I'll turn ONE PL/SQL object into a maintained utPLSQL test suite, in 3 gated
phases — you approve between each, nothing runs without your OK:

  Setup   repo → object → verify utPLSQL → confirm it's a DISPOSABLE database
  ① Refactor   analyze the object → findings + testability blockers      ┐
               (proposed diffs only — you pick which to apply)            │ you
  ② Generate   write the utPLSQL suite that characterizes today's behavior│ gate
               (meaningful, self-documenting test data)                   │ each
  ③ Run        compile (deps→object→suite) → run → coverage → a visual    ┘ phase
               results report

  🔒 Guard rails: the only DB writes are CREATE OR REPLACE of code objects
     + seeding test rows. NO drop / truncate / delete / ad-hoc DDL — ever.
     Tests auto-rollback, so they leave no trace.

  💡 Best practice: run this against a DISPOSABLE database — a cloned PDB, a
     container, or a throwaway cloud instance. Never point this at production.

  ✍️  Want the tests WITHOUT running them?  →  /utplsql-unit-cases-generator
```

Then proceed through Setup.

---

## Step 0 — Which repo / directory?
Ask the user which **source repo/directory** to work in. Offer the current working directory if it
looks like a PL/SQL repo (has `src/...`); otherwise ask for the path. Everything generated
(suites, fixtures, reports) goes under **this repo's `test/`**. Confirm before continuing.

## Step 1 — Which object?
If `$ARGUMENTS` names an object, use it; else ask **which procedure / function / package** to test.
Resolve its source file under `<repo>/src` (`.proc` / `.func` / `.spec`+`.body`). If you find zero
or several matches, show what you found and ask the user to pick the exact file. Echo the resolved
path and confirm. (If the object lives in a non-default schema, note it.)

## Step 2 — Verify the connection and utPLSQL
The repo should have `.claude/connection.json` = `{ "backend": "oracledb" }` and a **gitignored**
`.claude/db-credentials.local.json` = `{ "user", "password", "dsn" }` (`dsn` is
`host:port/service` or a full TLS descriptor). If credentials are missing, ask for them — never
guess, and never print a password back.

Run from the repo root (the runner walks **up** from cwd to find credentials):
```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" verify
```

Tell the user the result **explicitly**:
- **Installed** → *"✅ utPLSQL <version> — good to go."*
- **Not installed** (`ORA-00904: "UT"."VERSION"`; common on a fresh database) → **don't just
  stop, and don't install it silently.** Tell the user it's missing and offer the one-time install
  (`${CLAUDE_PLUGIN_ROOT}/references/running.md` → `install_utplsql.py`), which needs
  `CREATE ANY CONTEXT`, `DBMS_CRYPTO` and `DBMS_LOCK` granted. Re-verify before continuing. Do not
  proceed to Phase ① until `ut.version` resolves.
- **Connection error** → diagnose, don't retry blindly. `ORA-12506`/"listener refused" is an
  access-control-list rejection and happens *before* authentication, so the credentials are not the
  problem. A TLS handshake error usually means the database still requires mutual TLS.

Then **confirm the target is a DISPOSABLE database, not production**. Get an explicit yes before
any compile.

### One-time: stop the per-file permission prompts for `test/`
The pipeline writes several files under `<repo>/test/`. So the user isn't asked to approve each
one, ensure the repo's `.claude/settings.json` pre-allows writes there (merge, don't clobber an
existing file):
```json
{ "permissions": { "allow": [
  "Write(./test/**)", "Edit(./test/**)", "Read(./test/**)"
] } }
```
Mention you've done this. Everything under `test/` is generated/regenerated by the pipeline, so
it's safe to pre-approve; `src/` is **not** in the allowlist (it stays gated and is never
auto-edited).

---

## Step 3 — Resolve dependencies (handle tables missing from the repo)
Quickly grep the object's body for the tables/objects it touches (`FROM`/`INTO`/`UPDATE`/`JOIN`
`<schema>.<name>`). For each, check it's defined under `<repo>/src/`. If a dependency is **not in
the repo**, fetch its definition **READ-ONLY** from the database instead of guessing:
```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" describe <TABLE> [<TABLE> ...]
```
`describe` returns real `DBMS_METADATA` DDL (cols, types, NOT NULL, defaults, PK/UK/FK/CHECK),
falling back to catalog introspection. **Paste the relevant DDL into the Phase ① and ② delegation
prompts** so the agents reason about/seed the real shape. (The agents have no DB access — you are
their eyes here.) `describe` only reads; it never creates the table. If a dependency is missing
from *both* repo and DB, tell the user — that's a real gap to fix before testing.

## Phase ① — Refactor (propose → you approve → apply → compile)
Delegate to the **`plsql-refactor`** subagent for the **one** object (it reads the source, writes
`test/reports/<OBJ>.refactor.md` + `.json`, and stays read-only on `src/`). Include any dependency
DDL you fetched in Step 3.

Then **STOP and present** a concise summary: findings by severity, the testability blockers, and
each **proposed diff**. **Ask the user which diffs to apply** — all / a subset / none.
- For approved diffs: **apply them to the `src/` file(s) yourself**, then **compile**:
  `python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" compile <file>`. Report clean / show
  any `USER_ERRORS`; if a diff breaks compilation, revert it and tell the user.
- If the user approves none, continue with the object unchanged.

Do not apply anything without explicit approval. **Gate:** confirm the object compiles clean
before ②.

## Phase ② — Generate the test suite
Delegate to **`plsql-test-gen`**. It creates the **test workspace in the user's repo**:
```
<repo>/test/suites/ut_<object>.pks + .pkb     the utPLSQL suite (characterizes current behavior)
<repo>/test/fixtures/<entity>_fixture.sql     reusable seed packages (only if table-coupled)
```
using meaningful, self-documenting test data, and tagging any uncertain expected values
`-- VERIFY:`. **STOP and show** the user the files created + a one-line summary of the tests (and
any units left uncovered, with the reason). Ask to proceed to running.

## Phase ③ — Run + consolidate
Delegate to **`plsql-test-runner`**. It compiles (deps → object → suite), installs any fixtures,
runs the suite, writes `test/reports/junit.xml` (+ coverage), and updates
`test/reports/consolidated.md`. If a `-- VERIFY:` value was wrong, it reports **actual vs
expected** (it never edits a test to force-pass) — offer to have ② correct it and re-run.

**Present the consolidated result VISUALLY** (the runner agent writes a charted
`consolidated.md` — surface it, don't bury it): a ✅/❌ status line, a pass-rate bar, the **target
object's coverage** highlighted (note the whole-schema rate looks tiny only because it spans every
object), the per-test table grouped by context, and a **Refactoring suggestions** block that pulls
phase ①'s high/blocker findings forward (mapped to the test that characterizes each). Call out
real failures, blocked branches, and any corrected `-- VERIFY:` values. Point them at
`test/reports/`.

---

## After
Summarize the whole run visually in a few lines: object, refactors applied (if any), tests
generated, final ✅/❌ pass count + coverage. Mention they can run `/plsql-test <another object>`
to continue.
