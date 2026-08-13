# utPLSQL basics

[utPLSQL](https://www.utplsql.org/) is the standard open-source unit-test framework for Oracle
PL/SQL — "JUnit, but inside the database." A test suite **is an ordinary PL/SQL package**, and
special `--%` comments tell the framework which procedures are tests and how to run them. We
target **v3**.

## Anatomy
A suite is a package (spec + body). Annotations in the **spec** declare the catalog; the **body**
holds the logic.

```sql
CREATE OR REPLACE PACKAGE ut_my_object IS
  --%suite(my_object - what it does)        -- this package is a test suite
  --%suitepath(<project>.<domain>)          -- where it sits in the run tree

  --%context(some_unit)                      -- group tests for one program unit
  --%test(does X when Y)                     -- the next procedure is a test
  PROCEDURE does_x_when_y;
  --%endcontext
END ut_my_object;
/
```

> **Formatting rule that actually bites:** leave a **blank line** after the `--%suite(...)` block
> (and after each `--%context(...)` header) before the first `--%test`. Without it, utPLSQL can
> discover **0 suites** and the run silently reports nothing to do.

## The assertion: expect + matcher
```sql
ut.expect( l_actual ).to_equal( l_expected );
ut.expect( l_code ).to_be_null();
```
A test **passes** if no expectation failed and no unhandled error escaped. All `ut.expect` calls
in a test are evaluated and reported. Common matchers: `to_equal`, `to_be_null` / `to_be_not_null`,
`to_be_between`, `to_be_greater_than` / `_less_than`, `to_be_like`, `to_match` (regex),
`to_be_empty`, `to_have_count`, and `to_equal` on whole **cursors/collections** (row-by-row diff).

## Asserting an exception
```sql
--%test(raises ORA-22626 on a type mismatch)
--%throws(-22626)
PROCEDURE raises_on_mismatch;
```
The test passes only if the body raises that error number. Use this to characterize error paths.

Note what `--%throws` *cannot* do: it proves the error was raised, but tells you nothing about the
state left behind. To assert that a failed call changed no data, write an ordinary test that catches
the exception and then asserts on the table/`OUT` values.

## Lifecycle (per test)
```
discover tests (read annotations from USER_SOURCE)
for each test:
    SAVEPOINT
    run the body, record every ut.expect
    ROLLBACK to the savepoint    ← default --%rollback(auto): undoes all DML
emit a report
```
So fixtures inserted in a test (or in `--%beforeall`) leave **no trace** — provided nothing
COMMITs. **Never `COMMIT` in a test.** A `COMMIT` inside the *code under test* breaks this — see
`authoring.md`.

Setup/teardown hooks:
- `--%beforeall` / `--%afterall` — once per suite (e.g. seed shared fixtures)
- `--%beforeeach` / `--%aftereach` — around every test

## Running it
```sql
BEGIN ut.run('ut_my_object', ut_junit_reporter()); END;   -- run a suite, output JUnit XML
```
First arg: a suite name, a `--%suitepath` (prefix `:`, e.g. `:myproject.billing`), or a list.
Second arg: a **reporter** — `ut_documentation_reporter` (console), `ut_junit_reporter` (CI/XML),
`ut_coverage_cobertura_reporter` / `_html_reporter` (coverage).

This skill never runs anything. When you do want to run a generated suite, see
`running.md` — it drives all of the above through `scripts/oracledb_runner.py`.
