# The pipeline, layout & config

## The 3-phase pipeline (interactive & gated)
`/plsql-test` is a guided conversation. It first **asks**: (0) which repo/directory, (1) which
object. Then it verifies the environment and runs three bundled subagents in order, **pausing at a
gate between each** (all prompting happens in the main session — subagents can't ask):

```
WELCOME  show the user the whole plan (phases, guard rails, "use a disposable DB") up front
SETUP    repo → object
         → verify connection + utPLSQL (`oracledb_runner.py verify`)
              missing utPLSQL? → point at the one-time install, re-verify. Never install silently.
         → confirm the target DB is disposable, not production
         → pre-allow test/** writes in .claude/settings.json (no per-file prompts)
         → resolve deps: any table not in src/ → `oracledb_runner.py describe` (read-only) → feed DDL to ①/②
①  plsql-refactor      →  test/reports/<T>.refactor.md + .json
        │  findings + testability blockers + transactionControl(hasCommit/hasDdl)
   GATE  user picks which diffs to apply → the COMMAND applies them to src/ + compiles
②  plsql-test-gen      →  <repo>/test/suites/ut_<t>.pks/.pkb (+ test/fixtures/)
        │  characterization suite; uncertain values tagged -- VERIFY:
   GATE  user reviews the created files
③  plsql-test-runner   →  test/reports/consolidated.md (VISUAL: bars, per-test
           compile (deps→object→suite) → run → JUnit + coverage → roll up   table, refactor block)
```

Phases are **dependent** — ② reads ①'s JSON; ③ confirms ②'s `-- VERIFY:` values. **One object at a
time** (focused = fast); never skip a gate. You can also invoke any subagent directly via `/agents`
for a single phase. The refactor agent only *proposes*; the command applies the approved subset and
compiles it — `src/` is never touched without explicit approval.

The **feedback loop**: when ③ finds a test erroring/failing because ② guessed an expected value,
it reports **actual vs expected** so the value is corrected to match real behavior — it never
edits a test to force-pass. A genuine logic failure is surfaced as a real finding.

## Where things live (in the target source repo, not the plugin)
```
<repo>/
  src/...                         the object under test (edited only via approved phase-① diffs)
  test/
    suites/    ut_<object>.pks/.pkb      generated utPLSQL suites
    fixtures/  <entity>_fixture.sql      reusable seed builders (when needed)
    reports/   <object>.refactor.md/.json, junit.xml, coverage.xml, consolidated.md
```
`test/reports/junit.xml` + `coverage.xml` are generated artifacts (gitignore them); the
`*.refactor.md` and `consolidated.md` are review artifacts worth committing. Suites + fixtures are
source — commit them.

This is the same layout the `utplsql-unit-cases-generator` skill writes (it adds
`<object>.testgen.md`), so a suite produced there runs unchanged through phase ③ here.

## Per-repo config
The pipeline is generic — nothing is hardcoded to one schema/package/connection:
- **Connection.** The repo's `.claude/connection.json` says `{ "backend": "oracledb" }`;
  credentials live in the gitignored `.claude/db-credentials.local.json`
  (`{"user","password","dsn"}`) or `ORA_*` env vars. `dsn` is `host:port/service` or a full TLS
  descriptor. See `${CLAUDE_PLUGIN_ROOT}/references/running.md`.
  **Note:** `oracledb_runner.py` finds credentials by walking **up from the current working
  directory**, so invoke it with cwd = the target repo root.
- **Suitepath** defaults to `<project>.<domain>`; pick a value per repo and keep it consistent so
  `:<project>.<domain>` runs everything in that area.
- **Source layout** follows the repo's own convention (`src/Package/Spec|Body`, `src/Procedures`,
  `src/Functions`, `src/Tables`, …) — the agents resolve the target's file under `src/` and grep
  for callers.

## Scaling
- One target: `/plsql-test PARSE_STREET_TYPE`.
- Several: `/plsql-test BILLING ADJUSTMENT DA_PAYMENTS` (sequential chains; prioritize
  high-risk/financial packages first).
- The `consolidated.md` rollup accumulates across runs so you can track coverage growth per repo.

## Safety (non-negotiable) — guard rails
Run against a **disposable database** — a cloned PDB, a container, or a throwaway cloud instance;
confirm that with the user before anything non-SELECT. The pipeline's only writes to the DB are
compiling `CREATE OR REPLACE` objects + the suite, and seeding `INSERT` fixture rows
(auto-rolled-back). It never edits `src/` without explicit per-diff approval, never silences a red
test, and the backend **enforces** the guard rails — a top-level
`DROP`/`TRUNCATE`/`DELETE`/`ALTER`/`GRANT`/`RENAME`/`MERGE`/`UPDATE` or bare
`CREATE TABLE/INDEX/SEQUENCE` is **blocked** before it reaches the DB. To learn a missing table's
shape, use the read-only `describe` command — never `CREATE` it.
