#!/usr/bin/env python3
"""
install_utplsql.py — install utPLSQL v3 (single-schema) using ONLY python-oracledb.

No SQLcl, no JDK, no Oracle client, no admin rights on the workstation.

utPLSQL's install.sql is a SQL*Plus script, so this reimplements just enough of SQL*Plus
to run it faithfully:
  * reads the ordered include list out of install.sql itself, so the order is always the
    project's own and never hand-maintained here (it survives version upgrades),
  * substitutes &&ut3_owner with SQL*Plus dot-terminator semantics,
  * strips SQL*Plus-only directives, but ONLY between statements (see split_statements --
    stripping them line-wise corrupts PL/SQL that legitimately starts a line with SET or
    EXECUTE IMMEDIATE),
  * splits on '/' terminator lines and decides per statement whether a trailing ';'
    belongs to the object (PL/SQL) or must be removed (plain SQL DDL).

Re-runnable: everything is CREATE OR REPLACE, and "already exists" conditions are treated
as expected skips, so an interrupted install is finished by simply running this again.

Usage:
    python install_utplsql.py --source <utPLSQL-checkout>/source [--dry-run]

Credentials come from the same place as oracledb_runner.py: the gitignored
.claude/db-credentials.local.json, or ORA_USER / ORA_PASSWORD / ORA_DSN.

Privileges the target schema needs (grant these from an admin user first):
    grant connect, resource to <schema>;
    alter user <schema> quota unlimited on data;
    grant create view, create synonym to <schema>;
    grant create any context to <schema>;        -- installer hard-requires it
    grant execute on dbms_crypto  to <schema>;
    grant execute on dbms_lock    to <schema>;   -- output buffers; else they stay INVALID
    grant execute on dbms_profiler to <schema>;  -- only needed for coverage
"""

import argparse
import os
import re
import sys

import oracledb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from oracledb_runner import connect, load_credentials  # noqa: E402  (same credential convention)

# SQL*Plus-only directives. These are stripped ONLY between statements. Stripping them
# line-wise corrupts PL/SQL, because the same words begin legitimate source lines:
#     "  set col = val"          inside UPDATE
#     "  execute immediate ..."  inside a body
# 'exec'/'execute' are deliberately absent: SQL*Plus's EXEC only appears in
# install_component.sql, which this driver never executes.
SQLPLUS_DIRECTIVE = re.compile(
    r"^\s*(set|show|prompt|spool|whenever|column|rem|define|undefine|clear)\b",
    re.IGNORECASE,
)
# A PL/SQL object/block owns its trailing ';' -- plain SQL DDL must not keep one.
PLSQL_START = re.compile(
    r"^\s*(create\s+(or\s+replace\s+)?(noneditionable\s+|editionable\s+)?"
    r"(package|type|function|procedure|trigger)\b|declare\b|begin\b)",
    re.IGNORECASE,
)
LEADING_COMMENT = re.compile(r"^\s*(/\*.*?\*/|--[^\n]*\n)+", re.DOTALL)
# A fragment that is nothing but comments (common after the last ';' in a file).
COMMENT_ONLY = re.compile(r"^\s*(--[^\n]*\n?|/\*.*?\*/\s*)*\s*$", re.DOTALL)

# Conditions that mean "this object is already there", not "the install failed".
ALREADY_THERE = (
    "ORA-00955",   # name is already used by an existing object
    "ORA-01442",   # column to be modified to NOT NULL is already NOT NULL
    # A type with type/table dependents cannot be REPLACEd. Dropping it would be
    # destructive and is unnecessary: the existing type came from this same source
    # tree, so its definition already matches.
    "ORA-02303",
    "ORA-22866",
)


def substitute(text, owner):
    """SQL*Plus '&&var' / '&var' substitution. A single trailing '.' terminates the
    variable name and is consumed -- which is why install.sql writes
    '&&ut3_owner..ut_session_context' to produce 'OWNER.ut_session_context'."""
    return re.sub(r"&&?ut3_owner\.?", owner, text, flags=re.IGNORECASE)


def parse_includes(install_sql_text):
    """The ordered file list, taken from install.sql itself.

    Handles both forms it uses:
        @@install_component.sql 'core/ut_utils.pks'
        @@core/coverage/proftab.sql
    The privilege checks and the owner prompt are skipped: they need SQL*Plus argument
    passing, and the privileges are documented in this module's docstring instead."""
    skip = {"define_ut3_owner_param.sql", "check_object_grants.sql", "check_sys_grants.sql"}
    files = []
    for line in install_sql_text.splitlines():
        s = line.strip()
        if not s.startswith("@@"):
            continue
        m = re.match(r"@@install_component\.sql\s+'([^']+)'", s, re.IGNORECASE)
        if m:
            files.append(m.group(1))
            continue
        m = re.match(r"@@([^\s'\"]+)", s)
        if m and os.path.basename(m.group(1)) not in skip:
            files.append(m.group(1))
    return files


def split_statements(text):
    """Split one component file into executable statements."""
    chunks, cur = [], []
    for line in text.splitlines():
        if line.strip() == "/":
            chunks.append("\n".join(cur))
            cur = []
            continue
        # A directive only counts as one when nothing has accumulated yet -- i.e. it sits
        # between statements, exactly as SQL*Plus treats it. Inside a statement the same
        # word is source code and must be preserved.
        if not "".join(cur).strip() and SQLPLUS_DIRECTIVE.match(line):
            continue
        cur.append(line)
    chunks.append("\n".join(cur))

    out = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk or COMMENT_ONLY.match(chunk):
            continue
        body = LEADING_COMMENT.sub("", chunk)          # for classification only
        if PLSQL_START.match(body):
            out.append(chunk)                          # keep the trailing ';'
        else:
            # Plain SQL: a trailing ';' is a SQL*Plus terminator, not part of the statement.
            for part in chunk.split(";"):
                if part.strip() and not COMMENT_ONLY.match(part):
                    out.append(part.strip())
    return out


def run_statement(cur, stmt):
    """Returns ('ok'|'skip'|'warn'|'fail', detail)."""
    try:
        cur.execute(stmt)
        return "ok", ""
    except oracledb.Error as e:
        msg = str(e).splitlines()[0]
        if any(code in msg for code in ALREADY_THERE):
            return "skip", msg
        if "ORA-00911" in msg:                 # invalid character -> stray terminator
            try:
                cur.execute(stmt.rstrip().rstrip(";"))
                return "ok", ""
            except oracledb.Error as e2:
                return "fail", str(e2).splitlines()[0]
        if "ORA-24344" in msg:                 # success with compilation error
            return "warn", msg
        return "fail", msg


def recompile_invalid(cur, rounds=4):
    """Order-independent fixups: a body compiled before its dependency exists is INVALID
    until that dependency arrives. Repeat until it stops improving."""
    stmt_for = {
        "PACKAGE": "alter package {} compile",
        "PACKAGE BODY": "alter package {} compile body",
        "TYPE": "alter type {} compile",
        "TYPE BODY": "alter type {} compile body",
        "VIEW": "alter view {} compile",
        "PROCEDURE": "alter procedure {} compile",
        "FUNCTION": "alter function {} compile",
    }
    prev = None
    for _ in range(rounds):
        cur.execute("select object_type, object_name from user_objects where status = 'INVALID'")
        invalid = cur.fetchall()
        if not invalid or len(invalid) == prev:
            break
        prev = len(invalid)
        for otype, name in invalid:
            tmpl = stmt_for.get(otype)
            if not tmpl:
                continue
            try:
                cur.execute(tmpl.format(f'"{name}"'))
            except oracledb.Error:
                pass  # unresolved this round; the error report below is authoritative
    cur.execute("select count(*) from user_objects where status = 'INVALID'")
    return cur.fetchone()[0]


def main():
    ap = argparse.ArgumentParser(description="Install utPLSQL v3 single-schema via python-oracledb.")
    ap.add_argument("--source", required=True,
                    help="path to the utPLSQL checkout's source/ folder (holds install.sql)")
    ap.add_argument("--dry-run", action="store_true", help="show the plan, touch nothing")
    args = ap.parse_args()

    install_sql = os.path.join(args.source, "install.sql")
    if not os.path.exists(install_sql):
        sys.exit(f"No install.sql under {args.source}\n"
                 "Clone it first:  git clone https://github.com/utPLSQL/utPLSQL.git")

    with open(install_sql, encoding="utf-8") as f:
        includes = parse_includes(f.read())

    owner = load_credentials()["user"].upper()
    print(f"utPLSQL single-schema install -> {owner}")
    print(f"source : {args.source}")
    print(f"files  : {len(includes)}\n")
    if args.dry_run:
        for i, p in enumerate(includes[:15], 1):
            print(f"  {i:>3}. {p}")
        if len(includes) > 15:
            print(f"  ... and {len(includes) - 15} more")
        return 0

    counts = {"ok": 0, "skip": 0, "warn": 0, "fail": 0}
    failures = []

    with connect() as con, con.cursor() as cur:
        # install.sql's context statement, with SQL*Plus substitution applied.
        ctx = substitute("create or replace context &&ut3_owner._info "
                         "using &&ut3_owner..ut_session_context", owner)
        status, detail = run_statement(cur, ctx)
        print(f"  [{status.upper():<4}] context {owner}_INFO"
              + (f"  {detail}" if status in ("fail", "warn") else ""))
        if status == "fail" and "ORA-01031" in detail:
            print("\n  ^ Missing CREATE ANY CONTEXT. utPLSQL's installer hard-requires it and")
            print("    accepts no lesser grant. Install into a database where you can hold it.")
            return 1

        for idx, rel in enumerate(includes, 1):
            path = os.path.join(args.source, rel)
            if not os.path.exists(path):
                print(f"  [FAIL] {rel}  (file not found)")
                counts["fail"] += 1
                failures.append((rel, "file not found"))
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()

            worst, detail = "ok", ""
            for stmt in split_statements(substitute(text, owner)):
                st, dt = run_statement(cur, stmt)
                if st == "fail":
                    worst, detail = "fail", dt
                    break
                if st == "warn" and worst == "ok":
                    worst, detail = "warn", dt
                elif st == "skip" and worst == "ok":
                    worst = "skip"
            counts[worst] += 1
            if worst == "fail":
                failures.append((rel, detail))
            if worst in ("fail", "warn") or idx % 40 == 0:
                print(f"  [{worst.upper():<4}] {idx:>3}/{len(includes)} {rel}"
                      + (f"  -> {detail}" if detail else ""))

        print(f"\n  files: ok={counts['ok']} skip={counts['skip']} "
              f"warn={counts['warn']} fail={counts['fail']}")

        print("\n  Recompiling invalid objects...")
        still_invalid = recompile_invalid(cur)
        print(f"  invalid objects remaining: {still_invalid}")
        if still_invalid:
            cur.execute("""
                select distinct text from user_errors
                 where attribute = 'ERROR' and text like '%must be declared%'
            """)
            for (txt,) in cur.fetchall()[:5]:
                print(f"    ! {txt.strip()[:100]}")
            print("    (PLS-00201 on DBMS_LOCK means that grant is missing -- see the docstring)")

        cur.execute(r"""
            select type, name, line, position, text
              from user_errors
             where name not like 'BIN$%'
               and (name = 'UT' or name like 'UT\_%' escape '\')
               and attribute = 'ERROR'
             order by name, type, sequence
        """)
        errs = cur.fetchall()
        if errs:
            print(f"\n  COMPILATION ERRORS ({len(errs)}):")
            for t, n, line, pos, txt in errs[:25]:
                print(f"    {t} {n} {line}:{pos}  {txt.strip()[:110]}")
        else:
            print("\n  No compilation errors.")

        try:
            cur.execute("select ut.version from dual")
            version = cur.fetchone()[0]
            ok = still_invalid == 0 and not errs
            print(f"\n  RESULT: utPLSQL {version} INSTALLED"
                  + ("" if ok else "  (with problems above -- fix before running suites)"))
            return 0 if ok else 1
        except oracledb.Error as e:
            print(f"\n  RESULT: ut.version does not resolve -> {str(e).splitlines()[0]}")
            for rel, d in failures[:15]:
                print(f"    {rel}: {d}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
