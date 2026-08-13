---
name: utplsql-unit-cases-generator
description: Generate (write only — never run) a utPLSQL v3 unit test suite for one Oracle PL/SQL object, via a single-phase agent. Use when asked to write/author/generate utPLSQL test cases or a test suite for a package/procedure/function without refactoring it and without executing the tests, or to get a characterization suite for code review.
---

# utPLSQL Unit Cases Generator (generation only)

Turn one PL/SQL object into a **written** utPLSQL test suite. **One focused subagent, one phase —
generate.** Nothing is analyzed for refactoring, nothing is compiled, nothing is executed, and
`src/` is never touched. The deliverable is files in the repo's `test/` folder for a human to
review, commit, and run whenever they choose.

Invoke it as **`/utplsql-unit-cases-generator <target>`** — the guided flow lives in
**The flow** below. Run that flow whenever this skill is invoked with (or without) a target.

## Scope — read this twice
This skill **writes test cases and nothing else**. It does **NOT** analyze the object for
refactoring, does **NOT** propose or apply diffs, does **NOT** compile, and does **NOT** run the
suite or produce coverage.

If the user wants any of that, point them at the separate **`plsql-testing`** plugin —
**`/plsql-test <object>`** is the same conventions plus refactor analysis (phase ①) and
compile/run/coverage (phase ③). It's a sibling plugin in the same marketplace, so it may not be
installed; if it isn't, say so rather than assuming the command exists. Either way, don't quietly
do any of it inside this flow. To run a suite by hand, see
`${CLAUDE_PLUGIN_ROOT}/references/running.md`.

## Prerequisites
1. A PL/SQL source repo with the target object under `src/`. That's the only hard requirement —
   **no database connection and no utPLSQL install are needed to generate.**
2. A connection is *optional* and, if present, used **read-only** for one thing: fetching the DDL
   of a dependency table that isn't in the repo (`oracledb_runner.py describe`) so fixtures match
   the real column shape instead of guesses.

## Routing
| Task | Read |
|------|------|
| What is utPLSQL — annotations, `ut.expect`, lifecycle, `--%throws` | `${CLAUDE_PLUGIN_ROOT}/references/basics.md` |
| Write a suite: fixtures, COMMIT-proc `--%rollback(manual)`, overloads, **meaningful test data**, characterization | `${CLAUDE_PLUGIN_ROOT}/references/authoring.md` |
| This generation-only flow in depth: what's out of scope, the report, where files live, per-repo config | `references/generation.md` (this skill) |
| Later, when someone wants to actually run the suite: install utPLSQL, run it, get coverage | `${CLAUDE_PLUGIN_ROOT}/references/running.md` |

---

# The flow — interactive & gated

This is a **guided conversation**, NOT an autonomous run: ask each question below, **wait for the
answer**, and **stop at the review gate**. It works on **one object at a time**.

Golden rules: **one object at a time** (keeps it fast and focused — never wander the codebase);
**never edit `src/`**; **zero DB writes** — the only permitted DB call in this whole flow is the
read-only `oracledb_runner.py describe <TABLE>` DDL lookup. The subagent does one focused job and
returns — all questions/approvals happen in the main conversation (subagents can't ask).

## First — show the welcome & orient the user
Before asking anything, print this welcome so the user knows the whole plan up front. Fill in the
object name if one was given. Keep the box; adapt the wording.

```
╔══════════════════════════════════════════════════════════════════════╗
║   ✍️   utPLSQL Unit Cases Generator  ·  write-only                     ║
╚══════════════════════════════════════════════════════════════════════╝

I'll WRITE a utPLSQL test suite for ONE PL/SQL object — and stop there.
You review and run it whenever you're ready.

  Setup    repo → object → (optional) read-only connection for missing
           table DDL
  ① Generate  write the utPLSQL suite that characterizes today's behavior
              (meaningful, self-documenting test data) + a generation
              report: coverage, test inventory, values to verify, gaps
     → you review the files. Nothing is compiled or executed.

  🚫 Not in this flow: no refactoring analysis, no proposed code changes,
     no compile, no test run, no coverage. Need those? → the
     plsql-testing plugin (/plsql-test)

  🔒 Guard rails: src/ is never edited. ZERO database writes — the only DB
     call is a READ-ONLY table-DDL lookup, and even that is optional.

  💡 To run the suite later: /plsql-test <object> from the plsql-testing
     plugin — or references/running.md to do it by hand.
```

Then proceed through Setup.

## Step 0 — Which repo / directory?
Ask the user which **source repo/directory** to work in. Offer the current working directory if it
looks like a PL/SQL repo (has `src/...`); otherwise ask for the path. Everything generated (suite,
fixtures, report) goes under **this repo's `test/`**. Confirm before continuing.

## Step 1 — Which object?
If the invocation named an object, use it; else ask **which procedure / function / package** to write
tests for. Resolve its source file under `<repo>/src` (`.proc` / `.func` / `.spec`+`.body`). If you
find zero or several matches, show what you found and ask the user to pick the exact file. Echo the
resolved path and confirm. (If the object lives in a non-default schema, note it — it matters when
the suite is eventually run.)

## Step 2 — Is a read-only connection available? (ask — this is the user's choice)
Generation does **not** need a database. Ask only because dependency tables missing from the repo are
better described than guessed:

> **"Do you have a DB connection configured for this repo? I'd use it READ-ONLY, only to look up the
> DDL of tables that aren't in `src/`. Without it I can still generate — I'll just flag any table
> shape I had to assume."**

- **Yes / already configured** → confirm `<repo>/.claude/connection.json` says
  `{ "backend": "oracledb" }`, with credentials in the gitignored
  `<repo>/.claude/db-credentials.local.json` (`{"user","password","dsn"}`). Use it in Step 3 for
  `describe` **only**.
- **No** → fine. Skip Step 3's lookup and continue; the agent will flag assumed shapes. Do **not**
  walk the user through connection setup — it isn't needed to write tests.

**Do not** verify or install utPLSQL here, and **do not** ask them to confirm which database they're
pointed at: nothing is compiled or run, so there's nothing to protect against. Just mention once that
utPLSQL needs to be installed before the suite can run
(`${CLAUDE_PLUGIN_ROOT}/references/running.md`).

### One-time: stop the per-file permission prompts for `test/`
Generating a suite + report writes several files under `<repo>/test/`. So the user isn't asked to
approve each one, ensure the repo's `.claude/settings.json` pre-allows writes there (merge, don't
clobber an existing file):
```json
{ "permissions": { "allow": [
  "Write(./test/**)", "Edit(./test/**)", "Read(./test/**)"
] } }
```
Mention you've done this. Everything under `test/` is generated/regenerated by this flow, so it's
safe to pre-approve; `src/` is **not** in the allowlist (this flow never writes there at all).

## Step 3 — Resolve dependencies (handle tables missing from the repo)
Quickly grep the object's body for the tables/objects it touches (`FROM`/`INTO`/`UPDATE`/`JOIN`
`<schema>.<name>`). For each, check it's defined under `<repo>/src/`. If a dependency is **not in the
repo** and Step 2 gave you a connection, fetch its definition **READ-ONLY** rather than guessing:
```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" describe <TABLE> [<TABLE> ...]
```
`describe` returns real `DBMS_METADATA` DDL (cols, types, NOT NULL, defaults, PK/UK/FK/CHECK),
falling back to catalog introspection. **Paste the relevant DDL into the Phase ① delegation prompt**
so the agent seeds the real shape. (The agent has no DB access — you are its eyes here.) `describe`
only reads; it never creates the table. With no connection, tell the agent which shapes are unknown
and have it flag its assumptions. If a dependency is missing from *both* repo and DB, tell the
user — that's a real gap to fix before the suite can run.

## Phase ① — Generate the test suite
Delegate to the **`utplsql-unit-cases-generator`** subagent. It creates the **test workspace in the
user's repo**:
```
<repo>/test/suites/ut_<object>.pks + .pkb     the utPLSQL suite (characterizes current behavior)
<repo>/test/fixtures/<entity>_fixture.sql     reusable seed packages (only if table-coupled)
<repo>/test/reports/<OBJECT>.testgen.md       the generation report (the deliverable)
```
using meaningful, self-documenting test data, and tagging any uncertain expected values `-- VERIFY:`.
Include any dependency DDL you fetched in Step 3. Tell it explicitly that **nothing will be executed
afterward**, so it must (a) do its own COMMIT/DDL + testability scan and (b) surface every
`-- VERIFY:` value in the report.

**Then STOP and present the result VISUALLY** — the agent writes `<OBJECT>.testgen.md`; surface it,
don't bury it:
- the files created (clickable paths),
- a **coverage table**: one row per public unit/overload → # tests + scenarios covered, with a
  simple bar so it reads at a glance,
- the **test inventory** grouped by `--%context`,
- the **`-- VERIFY:` table** — flag these clearly as best-effort values that get confirmed on the
  first run,
- **not covered** — units/branches left uncovered, each with its reason and the seam needed,
- **observations** — COMMIT/DDL handling applied (`--%rollback(manual)` vs `(auto)`),
  non-deterministic inputs, testability blockers, any `-- FINDING:` surprising behavior
  characterized. Present as observations, **not** as proposed changes.

Be explicit in your summary that **the suite has not been compiled or run**, so no pass/fail or
coverage numbers exist yet. Never imply otherwise.

## After
Summarize in a few lines: object, files written, # of tests across N units, # of `-- VERIFY:` values
awaiting confirmation, anything left uncovered. Point them at `test/suites/` + `test/reports/`.

Then offer the two natural next steps:
- **run it** → `/plsql-test <object>`, if the sibling **`plsql-testing`** plugin is installed —
  its phase ③ compiles deps → object → suite, runs, and reports coverage (utPLSQL must be
  installed on the database first). To do it by hand instead,
  `${CLAUDE_PLUGIN_ROOT}/references/running.md` walks through the same steps, or
- **generate for another object** → `/utplsql-unit-cases-generator <another object>`.

Also mention the `plsql-testing` plugin if they now want the refactoring analysis this flow
skipped.

---

## Core principles
- **Generate only — never run, never refactor.** No compile, no execution, no coverage, no proposed
  diffs, no edits under `src/`.
- **Ask first.** Confirm repo and object up front, and stay focused on the one chosen object.
- **Characterization-first.** Tests assert what the code does *today* (even quirks), so a later
  refactor that changes behavior goes red. A red test is a real signal, never silenced by editing
  the test.
- **The report is the result.** With nothing executing, `test/reports/<T>.testgen.md` is the
  deliverable: coverage table, test inventory, every `-- VERIFY:` value, what's uncovered and why,
  and observations (COMMIT/DDL handling, non-deterministic inputs, testability blockers).
- **Own the transaction-control scan.** No refactor agent runs first, so the generator scans for
  `COMMIT`/DDL/non-determinism itself — that's what decides `--%rollback(manual)` vs `(auto)`.
- **Be honest about `-- VERIFY:`.** Uncertain expected values are best-effort guesses until a run
  confirms them. Every one is surfaced to the user, never buried in a file.
- **Read-only on the database, if it's touched at all.** The only DB call in this flow is
  `oracledb_runner.py describe <TABLE>` (read-only DDL lookup) — and it's optional. Nothing is
  created, compiled, or seeded.
- **Welcome the user.** Open with the banner above, stating plainly that this *writes* tests and does
  **not** run them, so expectations are set before anything happens.

## Scripts (this plugin)
- `${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py describe <TABLE>` — READ-ONLY DDL of a
  dependency table missing from the repo (feed it into the phase-① prompt). **The only script this
  flow may use.**
- `${CLAUDE_PLUGIN_ROOT}/scripts/install_utplsql.py` — installs utPLSQL v3 into a schema using
  python-oracledb only. Out of scope during generation; it exists for the later run
  (`${CLAUDE_PLUGIN_ROOT}/references/running.md`).
