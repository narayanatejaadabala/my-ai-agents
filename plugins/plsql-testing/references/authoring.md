# Authoring suites (conventions for generated tests)

Rules the test-generating agents follow so suites are uniform, deterministic, and meaningful.
Shared by both flows:

- **`/utplsql-unit-cases-generator`** — generate only. Nothing runs afterward, so *you* determine
  transaction control by scanning the body, and every uncertain value must be surfaced in the
  generation report.
- **`/plsql-test`** — the 3-phase pipeline. Phase ① hands you `transactionControl` in
  `test/reports/<TARGET>.refactor.json`, and phase ③ confirms your `-- VERIFY:` values on the
  first real run.

Where the two differ, it's only in *where a fact comes from* — the conventions below are identical.

## Naming & structure
- One test package per object: `ut_<object>` (lowercase). `--%suitepath(<project>.<domain>)`
  (per-repo config — see the flow's `workflow.md` / `generation.md`).
- One `--%test` per behavior, named `<unit>_<scenario>` (e.g. `is_number_valid_int`).
- Group a unit's tests with `--%context(<unit>)` / `--%endcontext`. One overload = its own tests.
- Drive `OUT`/`IN OUT` params via locals; assert **every** `OUT`, including error codes that
  should stay NULL on success.
- Leave a blank line after `--%suite(...)` and after each `--%context(...)` before the first
  `--%test` — without it utPLSQL can discover **0 suites** (see `basics.md`).

## Characterization-first
- Assert the code's **current** behavior, even when surprising — the suite is a regression net
  for refactoring. When behavior looks like a defect, still assert it, add a `-- FINDING:`
  comment, and make sure it reaches the human-readable report. Never encode the "fixed" behavior.
- **Mark uncertain values** `-- VERIFY:` (quirky string math, NLS-dependent output, rounding
  direction). Write your best assertion, then make sure it is *visible*: in the 3-phase flow
  phase ③ confirms or corrects it; in the generate-only flow nothing runs, so an unlisted
  `-- VERIFY:` is a silently-guessed assertion — list every one in the report.

## Meaningful test data (required)
- Use realistic, domain-recognizable inputs — real-shaped addresses, account numbers, config
  keys, rate codes — not `'x'`/`'foo'`/`1`.
- Make every value **self-documenting**: a one-line comment on any non-obvious input/expected
  value stating **why** it was chosen and which behavior/branch it targets. A reader should grasp
  the intent without executing it.
- Prefer fixture rows whose values *prove* the branch: an account that is both frozen **and**
  funded shows a rejection came from the status check, not an empty balance.

## Fixtures (table dependencies)
- Pure functions need none. For table-coupled units, seed minimal rows in `--%beforeall` using
  clearly test-only keys (prefix `UT_`) so they can never collide with real data; rely on
  `--%rollback(auto)` to clean up (do **not** COMMIT).
- Respect the real constraints: seed parents before children for FKs, and keep UNIQUE columns
  distinct per test so fixtures can't collide with each other.
- When several tables/lookup data are involved, extract a reusable builder into a **single**
  `test/fixtures/<entity>_fixture.sql` (package spec + body in the one file is fine) and call it
  from `--%beforeall`. **Do not split a fixture into `.pks`/`.pkb`** or keep two copies; one
  `.sql` is the source of truth. It is installed via `oracledb_runner.py script`, which runs
  multi-statement files.
- If only one table needs seeding, keep the seed inline in `--%beforeall`; a fixture package
  earns its place only when several tables are involved.
- If a unit reads reference data expected to exist on the target database, you may assert against
  it — but say so, and prefer seeding a known row you control for determinism.

## COMMIT / DDL inside the unit under test
A `COMMIT` (or DDL — implicit commit) inside the code under test **destroys utPLSQL's savepoint**,
so auto-rollback can't undo the changes and they persist.

How you learn this depends on the flow: from `transactionControl.hasCommit/hasDdl` in the refactor
JSON (3-phase), or from your own scan of the body (generate-only). Either way, when the unit
commits or does DDL:
- Put `--%rollback(manual)` on the test (or suite), and do your own cleanup: snapshot the affected
  rows in `--%beforeall`, run the test, **restore** them in `--%afterall`. You own cleanup because
  utPLSQL no longer can.
- Record the decision and its reason in the report.
- In the 3-phase flow it is also worth recommending (in the refactor report) that the commit move
  to the caller so the core logic becomes cleanly testable — work around it only when you must.
  The generate-only flow never proposes code changes; it records the observation instead.

When the scan finds no `COMMIT`, `ROLLBACK`, `SAVEPOINT`, `EXECUTE IMMEDIATE`, DDL or
`AUTONOMOUS_TRANSACTION`, say so explicitly and stay on the default `--%rollback(auto)`; manual
snapshot/restore would only add risk.

## Exceptions
Use `--%throws(-NNNNN)` to assert a unit raises a specific `ORA-`/app error, rather than trying to
capture it manually. Where the *post-failure state* matters, add a separate test that catches the
error and asserts the data and `OUT` params were left untouched — `--%throws` proves the raise, not
what it left behind.

## Constraints vs. code
When the table's own CHECK/FK constraints enforce a rule, a test feeding bad input characterizes
**the DDL**, not the package — the error will be a raw `ORA-02290`/`ORA-01400`, not the unit's
application error. Write those tests if they're informative, but say in the report which ones they
are: they fail if a constraint is dropped even though the package never changed.

## Don't fake coverage
If a branch is unreachable as-written (e.g. a compile-time-constant debug guard), only fires on a
real DB fault, or needs a second concurrent session (row locking), **leave it uncovered** and list
it with the seam that would be needed. Never contort a test to "cover" something it can't
legitimately reach.
