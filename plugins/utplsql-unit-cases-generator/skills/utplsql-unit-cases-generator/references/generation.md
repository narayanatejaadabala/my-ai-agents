# The generation-only flow, layout & config

## The single-phase flow (interactive & gated)
`/utplsql-unit-cases-generator` is a guided conversation. It first **asks**: (0) which repo/directory,
(1) which object, (2) whether a read-only connection is available for missing-table DDL. Then it runs
one bundled subagent and **stops for review** (all prompting happens in the main session — subagents
can't ask):

```
WELCOME  state plainly: this WRITES utPLSQL tests and does NOT run them
SETUP    repo → object → (optional) read-only connection for missing-table DDL
         → pre-allow test/** writes in .claude/settings.json (no per-file prompts)
         → resolve deps: any table not in src/ → `oracledb_runner.py describe` (read-only) → feed DDL to ①
①  utplsql-unit-cases-generator subagent
        →  <repo>/test/suites/ut_<t>.pks/.pkb (+ test/fixtures/)
        →  <repo>/test/reports/<T>.testgen.md   (the reviewable deliverable)
   GATE  user reviews the created files + report. NOTHING is compiled or executed.
HANDOFF  how to run it later: /plsql-test <T> (plsql-testing plugin), or running.md by hand
```

**One object at a time** (focused = fast). There is exactly one phase here by design.

## What this flow does NOT do
Deliberately out of scope:
- **No refactor analysis, no proposed diffs, no `src/` edits.**
- **No compile, no execution, no JUnit, no coverage, no consolidated results.**
- **No utPLSQL install/verify step.** utPLSQL isn't needed to *write* a suite. Mention it's required
  before a run and point at `running.md`; never block generation on it.
- **No connection setup, no database provisioning.** Only needed to run.

If the user wants any of that, point them at the sibling **`plsql-testing`** plugin
(**`/plsql-test`**) — it is this flow's phase ② plus a refactor phase before and a run phase
after. It is a separate install, so don't assume it's present. To run a suite by hand instead,
`${CLAUDE_PLUGIN_ROOT}/references/running.md` covers it end to end.

## The two responsibilities a generate-only flow must absorb
Because no analysis phase runs before the generator and no run phase after it, the generator owns
exactly two extra things:

1. **Transaction-control + testability scan.** The generator greps the body itself for `COMMIT` /
   `ROLLBACK` / `SAVEPOINT` / `EXECUTE IMMEDIATE` / DDL / `AUTONOMOUS_TRANSACTION` / `SYSDATE` /
   `DBMS_RANDOM` / sequences / calls into other packages. This decides `--%rollback(manual)` +
   snapshot-restore teardown vs the default `--%rollback(auto)`, and which branches are legitimately
   unreachable. Findings go in the report's **Observations** — as observations, not diffs.
2. **Surfacing `-- VERIFY:` values.** Nothing runs to confirm a guessed expected value, so every
   `-- VERIFY:` tag must appear in the report's table **and** in the agent's final message. An
   unlisted `-- VERIFY:` is a silently-guessed assertion — that's the one real risk of a
   generate-only flow, so it's made explicit instead of hidden.

## Where things live (in the target source repo, not the plugin)
```
<repo>/
  src/...                         the object under test (unchanged — never edited, never compiled here)
  test/
    suites/    ut_<object>.pks/.pkb      generated utPLSQL suites
    fixtures/  <entity>_fixture.sql      reusable seed builders (when needed)
    reports/   <object>.testgen.md       the generation report (coverage, VERIFY list, observations)
```
Identical to the `plsql-testing` plugin's layout on purpose — a suite generated here is picked up
unchanged by its phase ③ later, which adds `junit.xml`, `coverage.xml`, and `consolidated.md`
alongside. Suites, fixtures, and `*.testgen.md` are source/review artifacts —
commit them.

## Per-repo config
Nothing is hardcoded to one schema/package/connection:
- **Connection** is **optional** here and read-only. If the repo has a `.claude/connection.json`
  pointer (`{ "backend": "oracledb" }`), it's used *only* for `oracledb_runner.py describe <TABLE>`
  to learn a missing dependency table's shape. Credentials live in the gitignored
  `.claude/db-credentials.local.json` (`{"user","password","dsn"}`). No connection ⇒ generation still
  proceeds; the agent flags any table shape it had to assume.
- **Suitepath** defaults to `<project>.<domain>` — pick a value per repo and keep it consistent, so
  `:<project>.<domain>` runs everything in that area.
- **Source layout** follows the repo's own convention (`src/Package/Spec|Body`, `src/Procedures`,
  `src/Functions`, `src/Tables`, …) — the agent resolves the target's file under `src/`.

## Scaling
- One target: `/utplsql-unit-cases-generator PARSE_STREET_TYPE`.
- Several: `/utplsql-unit-cases-generator BILLING ADJUSTMENT DA_PAYMENTS` (sequential — one object
  fully generated + reviewed before the next; prioritize high-risk/financial packages first).
- Because nothing executes, batches are cheap and safe — but review each report before moving on, or
  the `-- VERIFY:` values pile up unconfirmed.

## Safety (non-negotiable) — guard rails
This flow performs **zero DB writes**: no compile, no `CREATE OR REPLACE`, no fixture seeding, no
test execution. The only possible DB call is the read-only `describe` DDL lookup — never `CREATE` a
missing table. It never edits `src/`, never silences a red test, and never claims a suite passed or
compiled. Written suites/fixtures contain no `COMMIT`/`DROP`/`TRUNCATE`/`DELETE`/DDL — seeds are
`INSERT` + `--%rollback(auto)`.

When the suite is eventually run, the usual rule applies: **run it against a disposable database —
a cloned PDB, a container, or a throwaway cloud instance — never production.** Running compiles code
objects and seeds rows; generating does neither.
