# Installing utPLSQL and running a suite

Everything here uses **python-oracledb only** — no SQLcl, no JDK, no Oracle client, no admin
rights. Two audiences read this file:

- **`/plsql-test` phase ③** (the `plsql-test-runner` agent) — it automates steps 3–5 below.
- **`/utplsql-unit-cases-generator` users** — that flow never runs anything, so this is the
  separate, deliberate step you drive yourself once you're ready.

Steps 0–2 (prerequisites and installing utPLSQL) are the same either way, and are done **once per
database**.

> **Run against a disposable database.** Compiling code objects and seeding rows are real writes.
> Use a cloned PDB, a container (Oracle Database Free), or a throwaway cloud instance — never
> production.

## 0. Prerequisites

```bash
python -m pip install --user -r "${CLAUDE_PLUGIN_ROOT}/scripts/requirements.txt"
```

In the source repo:
- `.claude/connection.json` → `{ "backend": "oracledb" }`
- `.claude/db-credentials.local.json` → `{ "user": "...", "password": "...", "dsn": "..." }`

`dsn` is either `host:port/service` or a full TLS descriptor (what a cloud console hands you).
Make sure `*.local.json` is gitignored — it holds a password.

## 1. Verify the connection and whether utPLSQL is installed

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" verify
```

- `[ OK ] connected as X; utPLSQL v3.x.y` → skip to step 3.
- `utPLSQL NOT INSTALLED` (`ORA-00904: "UT"."VERSION"`) → step 2.
- A connection error is not the same as a missing framework. `ORA-12506` / "listener refused"
  usually means an **access control list** is rejecting your IP, not that credentials are wrong —
  the listener rejects before authentication. A TLS handshake error usually means the database
  still requires mutual TLS (mTLS) while you're connecting without a wallet.

## 2. Install utPLSQL (only if missing)

```bash
git clone https://github.com/utPLSQL/utPLSQL.git          # or use an existing checkout
python "${CLAUDE_PLUGIN_ROOT}/scripts/install_utplsql.py" --source <checkout>/source --dry-run
python "${CLAUDE_PLUGIN_ROOT}/scripts/install_utplsql.py" --source <checkout>/source
```

This does a **single-schema** install into the connected user. It reads the ordered file list out of
utPLSQL's own `install.sql`, so it stays correct across versions. It is re-runnable: a partial
install is completed by running it again.

**Privileges the installer needs** (grant from an admin user before running):

```sql
grant connect, resource to <schema>;
alter user <schema> quota unlimited on data;   -- tablespace name varies
grant create view, create synonym to <schema>;
grant create any context to <schema>;          -- the one managed databases often refuse
grant execute on dbms_crypto to <schema>;
grant execute on dbms_lock   to <schema>;      -- output buffers need it
grant execute on dbms_profiler to <schema>;    -- only for coverage
```

Two of these fail loudly and are worth checking *first*:
- **`CREATE ANY CONTEXT`** — utPLSQL's installer requires it, and compares your privileges after
  stripping `" ANY"`, so no lesser grant satisfies it. Locked-down managed databases may refuse to
  grant it at all; if so, utPLSQL cannot be installed there and you need a database where you hold
  admin (a container is the easy answer).
- **`DBMS_LOCK`** — without it the output-buffer type bodies compile INVALID, `ut.version` may still
  resolve, and runs then fail in confusing ways. `install_utplsql.py` recompiles invalid objects at
  the end and reports the count; **it should be 0**.

## 3. Compile dependencies → object → suite

Order matters; compile in dependency order.

```bash
R="${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py"
python "$R" script  src/Tables/*.tab                       # multi-statement files
python "$R" compile src/Package/Spec/<object>.spec
python "$R" compile src/Package/Body/<object>.body
python "$R" script  test/fixtures/*.sql                    # if the suite uses fixtures
python "$R" compile test/suites/ut_<object>.pks
python "$R" compile test/suites/ut_<object>.pkb
```

`compile` is for single-object files (`CREATE OR REPLACE`); `script` runs multi-statement SQL.
Failures print `USER_ERRORS` with line/position.

## 4. Run

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/oracledb_runner.py" run ut_<object> \
       --coverage --report-dir test/reports
```

Writes `test/reports/junit.xml` (+ coverage), prints a per-test summary, and exits non-zero on
failure. Run a whole area with a suitepath: `run :<project>.<domain>`.

## 5. Reconcile the `-- VERIFY:` values

The generation report lists every assertion the generator was unsure about. The first run is what
settles them.

- A `-- VERIFY:` test that **passes** → delete the tag; the value is now confirmed.
- A `-- VERIFY:` test that **fails** → the *expected* value was the guess, not the code. Read the
  actual, confirm it is genuinely correct behavior, then update the assertion and drop the tag.
- **Never edit a test purely to make it green.** A failing characterization test on code you did not
  change is a real signal. If a non-`VERIFY:` test fails, investigate the code, not the test.

Coverage note: the whole-schema percentage looks tiny because it spans every object in the schema.
Read the **target object's** coverage row, not the total.
