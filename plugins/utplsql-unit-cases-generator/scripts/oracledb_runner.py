#!/usr/bin/env python3
"""
oracledb_runner.py — pure-Python Oracle access for the utplsql-unit-cases-generator skill.

Uses python-oracledb in THIN mode, so it needs no Oracle client, no JDK and no admin
rights:  python -m pip install --user oracledb

The generator skill itself only ever calls `describe` (a READ-ONLY DDL lookup for a
dependency table that is not in the repo). The other subcommands exist so that whoever
runs the generated suite later can do so without any extra tooling.

Connection: the repo's .claude/connection.json says {"backend":"oracledb"}. Credentials
are read from a gitignored sibling file .claude/db-credentials.local.json ->
{"user","password","dsn"} (dsn = host:port/service, or a full TLS descriptor), or from
env vars ORA_USER / ORA_PASSWORD / ORA_DSN. Credentials are NEVER printed or committed.

Subcommands:
  verify                          -> prints utPLSQL version (or that it's missing)
  compile <file> [<file> ...]     -> CREATE OR REPLACE each single-object file; [ OK ]/[FAIL] + USER_ERRORS
  script  <file> [<file> ...]     -> run MULTI-statement SQL (fixtures/setup: pkg spec+body, INSERT seed)
  describe <name> [<name> ...]    -> READ-ONLY: dump table/object DDL for a dependency missing from the repo
  run <suite> [--coverage] [--report-dir DIR]
                                  -> ut.run JUnit -> <report-dir>/junit.xml; RESULT + RUNTESTS_JSON
                                     (per-test cases + per-class coverage %); exit 1 on fail

Guard rails: this backend NEVER runs ad-hoc DDL/destructive SQL. A top-level DROP/TRUNCATE/
DELETE/ALTER/GRANT/REVOKE/RENAME/MERGE/UPDATE, or a bare CREATE TABLE/INDEX/SEQUENCE/... (not
CREATE OR REPLACE of a code object), is [BLOCKED] before execution.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import oracledb
except ImportError:
    sys.exit("python-oracledb not installed. Run:  python -m pip install --user oracledb")

# Windows consoles default to cp1252, which can't encode the visual bar glyphs (█/░) or DDL
# box-drawing. Force UTF-8 on our streams so the visual output never crashes the run.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

EXT_TYPE = {
    ".spec": "PACKAGE", ".body": "PACKAGE BODY", ".pks": "PACKAGE", ".pkb": "PACKAGE BODY",
    ".func": "FUNCTION", ".proc": "PROCEDURE", ".view": "VIEW", ".trig": "TRIGGER",
    ".types": "TYPE", ".tps": "TYPE", ".tpb": "TYPE BODY", ".sql": None,
}

# A statement that starts a PL/SQL block — only a '/' line terminates it (a bare ';' does not).
_PLSQL_START = re.compile(
    r"^\s*(declare|begin|create(\s+or\s+replace)?\s+(package|procedure|function|trigger|type))",
    re.IGNORECASE)
# Extract the object created by a CREATE statement, to check USER_ERRORS after a script.
_CREATE_OBJ = re.compile(
    r"create\s+(?:or\s+replace\s+)?(package\s+body|type\s+body|package|procedure|function|trigger|type)"
    r"\s+(?:\"?[\w$]+\"?\.)?\"?([\w$]+)\"?",
    re.IGNORECASE)

# --- guard rails --------------------------------------------------------------
# This backend NEVER runs ad-hoc destructive or schema DDL. Code objects
# are deployed via CREATE OR REPLACE; schema changes belong in your repo's own migration
# scripts; data is seeded with INSERT and cleaned up by utPLSQL's auto-rollback. A top-level
# DROP / TRUNCATE / DELETE / ALTER / GRANT / REVOKE / RENAME / MERGE / UPDATE — or a bare
# CREATE TABLE/INDEX/SEQUENCE/... (anything that isn't CREATE OR REPLACE of a code object)
# — is rejected before execution. (DML *inside* a CREATE OR REPLACE body is part of the
# object definition, not a top-level statement, so it is unaffected.)
_DANGEROUS = re.compile(
    r"^\s*(?P<op>drop|truncate|delete|alter|grant|revoke|rename|merge|update)\b"
    r"|^\s*create\s+(?!or\s+replace\b)"
    r"(?P<ddl>table|index|sequence|materialized|tablespace|user|role|database|directory|"
    r"public\s+synonym|synonym)\b",
    re.IGNORECASE)


def _dangerous_op(stmt: str) -> str | None:
    """Return the blocked keyword if a TOP-LEVEL statement violates the guard rails, else None."""
    m = _DANGEROUS.match(_strip_leading_comments(stmt))
    if not m:
        return None
    return (m.group("op") or m.group("ddl") or "ddl").upper().replace("  ", " ")


# --- repo / config discovery --------------------------------------------------
def repo_root() -> Path:
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True).stdout.strip()
        if top:
            return Path(top)
    except Exception:
        pass
    return Path.cwd()


def _find_up(filename: str) -> Path | None:
    d = Path.cwd().resolve()
    while True:
        cand = d / ".claude" / filename
        if cand.exists():
            return cand
        if d.parent == d:
            return None
        d = d.parent


def load_credentials() -> dict:
    # Env vars win (good for CI); else the gitignored .claude/db-credentials.local.json.
    if os.environ.get("ORA_USER") and os.environ.get("ORA_DSN"):
        return {"user": os.environ["ORA_USER"],
                "password": os.environ.get("ORA_PASSWORD", ""),
                "dsn": os.environ["ORA_DSN"]}
    f = _find_up("db-credentials.local.json")
    if not f:
        sys.exit("No credentials. Set ORA_USER/ORA_PASSWORD/ORA_DSN, or create a gitignored "
                 ".claude/db-credentials.local.json {\"user\",\"password\",\"dsn\"}. "
                 "See references/running.md in the utplsql-unit-cases-generator skill.")
    c = json.loads(f.read_text(encoding="utf-8"))
    for k in ("user", "password", "dsn"):
        if k not in c:
            sys.exit(f"{f} is missing '{k}'.")
    return c


def connect():
    c = load_credentials()
    return oracledb.connect(user=c["user"], password=c["password"], dsn=c["dsn"])  # thin mode


# --- helpers ------------------------------------------------------------------
def _strip_terminator(ddl: str) -> str:
    lines = ddl.rstrip().splitlines()
    while lines and lines[-1].strip() in ("/", ""):
        lines.pop()
    return "\n".join(lines)


def _strip_leading_comments(seg: str) -> str:
    """Drop leading blank / '--' comment lines so a CREATE preceded by a header
    comment block is still recognized (regexes below use \\s+ so they span newlines,
    e.g. 'CREATE OR REPLACE\\nPACKAGE x')."""
    lines = seg.split("\n")
    i = 0
    while i < len(lines) and (not lines[i].strip() or lines[i].strip().startswith("--")):
        i += 1
    return "\n".join(lines[i:])


def _split_sql(text: str) -> list[str]:
    """Split a SQL*Plus-style script into executable statements (oracledb takes one at a time).

    Rule: a line that is just '/' terminates a statement/block (the PL/SQL convention). Within a
    segment, a PL/SQL block (declare/begin/create package|procedure|function|trigger|type ...) is
    kept whole; plain SQL is split on ';'. Handles package spec+body fixtures and DDL+seed scripts.
    """
    out: list[str] = []
    for seg in re.split(r"(?m)^[ \t]*/[ \t]*$", text.replace("\r\n", "\n")):
        seg = seg.strip()
        if not seg:
            continue
        if _PLSQL_START.match(_strip_leading_comments(seg)):
            out.append(seg)                      # PL/SQL object/block — run whole
        else:
            for stmt in seg.split(";"):          # plain SQL — one per ';'
                if stmt.strip():
                    out.append(stmt.strip())
    return out


def _object_errors(cur, name: str, otype: str | None) -> list[str]:
    sql = ("select line, position, text from user_errors "
           "where name = upper(:1)" + (" and type = :2" if otype else "") + " order by sequence")
    cur.execute(sql, ([name, otype] if otype else [name]))
    return [f"{r[0]}:{r[1]}  {r[2].strip()}" for r in cur.fetchall()]


def _fetch_dbms_output(cur) -> str:
    chunk = 200
    arr = cur.arrayvar(str, chunk)
    num = cur.var(int)
    out: list[str] = []
    while True:
        num.setvalue(0, chunk)
        cur.callproc("dbms_output.get_lines", [arr, num])
        n = num.getvalue()
        out.extend(v for v in arr.getvalue()[:n] if v is not None)
        if n < chunk:
            break
    return "\n".join(out)


def _parse_coverage(cov_xml: str) -> dict:
    """Pull per-class line coverage out of a Cobertura report so phase ③ can render it.
    Returns {overall_pct, classes:[{name, pct, covered, valid}]} (best-effort; {} if unparseable)."""
    try:
        root = ET.fromstring(cov_xml)
    except ET.ParseError:
        return {}
    classes = []
    for cls in root.iter("class"):
        valid = covered = 0
        for ln in cls.iter("line"):
            valid += 1
            if int(ln.get("hits", "0") or 0) > 0:
                covered += 1
        if valid:
            classes.append({"name": cls.get("name") or cls.get("filename") or "?",
                            "pct": round(100.0 * covered / valid, 1),
                            "covered": covered, "valid": valid})
    tot_valid = sum(c["valid"] for c in classes)
    tot_cov = sum(c["covered"] for c in classes)
    overall = round(100.0 * tot_cov / tot_valid, 1) if tot_valid else None
    classes.sort(key=lambda c: c["valid"], reverse=True)
    return {"overall_pct": overall, "classes": classes}


def _bar(pct: float, width: int = 24) -> str:
    """A unicode progress bar for the console (the consolidated report draws its own)."""
    pct = max(0.0, min(100.0, pct or 0.0))
    filled = int(round(width * pct / 100.0))
    return "█" * filled + "░" * (width - filled)


# --- subcommands --------------------------------------------------------------
def cmd_describe(args) -> int:
    """READ-ONLY: print the definition of table(s)/object(s) that aren't checked into the repo,
    so the refactor / test-gen agents can understand a dependency whose DDL is missing locally.
    Tries DBMS_METADATA.GET_DDL; falls back to column + constraint introspection. No writes."""
    with connect() as c, c.cursor() as cur:
        try:  # cleaner DDL when permitted; harmless if it fails
            cur.callproc("dbms_metadata.set_transform_param",
                         [-1, "SEGMENT_ATTRIBUTES", False])
            cur.callproc("dbms_metadata.set_transform_param", [-1, "STORAGE", False])
        except oracledb.DatabaseError:
            pass
        for raw in args.names:
            owner, _, obj = raw.partition(".")
            if not obj:
                owner, obj = None, owner
            obj = obj.upper()
            owner = owner.upper() if owner else None
            cur.execute(
                "select owner, object_type from all_objects "
                "where object_name = :1 and owner = nvl(:2, sys_context('userenv','current_schema')) "
                "and object_type in ('TABLE','VIEW','MATERIALIZED VIEW','SEQUENCE','TYPE') "
                "and rownum = 1", [obj, owner])
            row = cur.fetchone()
            print(f"\n===== {raw.upper()} " + "=" * max(0, 60 - len(raw)))
            if not row:
                print(f"-- NOT FOUND in the connected schema (owner={owner or 'current'}). "
                      f"Check the name / synonym / cross-schema grant.")
                continue
            real_owner, otype = row
            try:  # preferred: exact, reproducible DDL
                cur.execute("select dbms_metadata.get_ddl(:1, :2, :3) from dual",
                            [otype.replace(" ", "_"), obj, real_owner])
                val = cur.fetchone()[0]
                ddl = val.read() if hasattr(val, "read") else str(val)
                print(ddl.strip())
                continue
            except Exception as e:
                print(f"-- DBMS_METADATA.GET_DDL unavailable ({str(e).splitlines()[0]}); "
                      f"falling back to column introspection.")
            # Fallback: columns + constraints (read-only catalog views).
            cur.execute(
                "select column_name, data_type, data_length, data_precision, data_scale, "
                "nullable, data_default from all_tab_columns "
                "where table_name = :1 and owner = :2 order by column_id", [obj, real_owner])
            print(f"TABLE {real_owner}.{obj}  (columns):")
            for cn, dt, dl, dp, ds, nul, dflt in cur.fetchall():
                if dt in ("NUMBER",) and dp:
                    typ = f"NUMBER({dp}{','+str(ds) if ds else ''})"
                elif dt in ("VARCHAR2", "CHAR", "NVARCHAR2", "NCHAR"):
                    typ = f"{dt}({dl})"
                else:
                    typ = dt
                d = f" DEFAULT {str(dflt).strip()}" if dflt else ""
                print(f"  {cn:<30} {typ}{d}{'' if nul == 'Y' else ' NOT NULL'}")
            cur.execute(
                "select c.constraint_type, c.constraint_name, c.search_condition_vc, "
                "c.r_constraint_name from all_constraints c "
                "where c.table_name = :1 and c.owner = :2 and c.constraint_type in ('P','U','R','C')",
                [obj, real_owner])
            for ctype, cname, cond, rname in cur.fetchall():
                kind = {"P": "PRIMARY KEY", "U": "UNIQUE", "R": "FOREIGN KEY", "C": "CHECK"}[ctype]
                detail = f" ({cond})" if ctype == "C" and cond else ""
                print(f"  CONSTRAINT {cname}  {kind}{detail}")
    return 0


def cmd_verify(_args) -> int:
    with connect() as c, c.cursor() as cur:
        cur.execute("select user from dual")
        user = cur.fetchone()[0]
        try:
            cur.execute("select ut.version from dual")
            ver = cur.fetchone()[0]
            print(f"[ OK ] connected as {user}; utPLSQL {ver}")
            return 0
        except oracledb.DatabaseError as e:
            print(f"[FAIL] connected as {user}; utPLSQL NOT INSTALLED ({str(e).splitlines()[0]})")
            return 1


def cmd_compile(args) -> int:
    any_fail = False
    with connect() as c, c.cursor() as cur:
        for f in args.files:
            p = Path(f)
            if not p.is_absolute():
                p = repo_root() / f
            otype = EXT_TYPE.get(p.suffix.lower())
            name = p.stem
            label = f"{name.upper()} ({otype})" if otype else name.upper()
            body = _strip_terminator(p.read_text(encoding="utf-8"))
            blocked = _dangerous_op(body)
            if blocked:
                any_fail = True
                print(f"[BLOCKED] {label} -- guard rails forbid a top-level {blocked} statement. "
                      f"Code objects deploy via CREATE OR REPLACE; schema/data changes don't run here.")
                continue
            try:
                cur.execute(body)
                errs = _object_errors(cur, name, otype)
            except Exception as e:
                errs = [str(e).splitlines()[0]]
            if errs:
                any_fail = True
                print(f"[FAIL] {label} -- {len(errs)} error(s):")
                for e in errs:
                    print(f"   {e}")
            else:
                print(f"[ OK ] {label} compiled clean")
    print("RESULT: " + ("FAIL -- fix the errors above and recompile." if any_fail else "PASS"))
    return 1 if any_fail else 0


def cmd_script(args) -> int:
    """Run multi-statement SQL file(s) — for fixtures / setup that aren't a single object
    (e.g. a fixture package spec+body in one .sql, or DDL + seed rows)."""
    any_fail = False
    with connect() as c, c.cursor() as cur:
        for f in args.files:
            p = Path(f)
            if not p.is_absolute():
                p = repo_root() / f
            stmts = _split_sql(p.read_text(encoding="utf-8"))
            print(f"-- {p.name}: {len(stmts)} statement(s)")
            created: list[tuple[str, str]] = []   # (name, type) to check USER_ERRORS after
            for idx, stmt in enumerate(stmts, 1):
                blocked = _dangerous_op(stmt)
                if blocked:
                    any_fail = True
                    print(f"   [BLOCKED] statement {idx}: guard rails forbid a top-level {blocked}. "
                          f"Seed data with INSERT; put schema changes in a migration script.")
                    print(f"          {' '.join(stmt.split())[:90]}")
                    continue
                m = _CREATE_OBJ.match(_strip_leading_comments(stmt))
                try:
                    cur.execute(stmt)
                    if m:
                        created.append((m.group(2), m.group(1).upper()))
                except Exception as e:
                    any_fail = True
                    print(f"   [FAIL] statement {idx}: {str(e).splitlines()[0]}")
                    print(f"          {' '.join(stmt.split())[:90]}")
            for name, otype in created:           # report objects created with compile errors
                errs = _object_errors(cur, name, otype)
                if errs:
                    any_fail = True
                    print(f"   [FAIL] {name.upper()} ({otype}) -- {len(errs)} error(s):")
                    for e in errs:
                        print(f"      {e}")
                else:
                    print(f"   [ OK ] {name.upper()} ({otype})")
        if not any_fail:
            c.commit()  # fixtures/setup persist; tests still auto-rollback their own DML
    print("RESULT: " + ("FAIL" if any_fail else "PASS"))
    return 1 if any_fail else 0


def cmd_run(args) -> int:
    report_dir = Path(args.report_dir) if args.report_dir else (repo_root() / "test" / "reports")
    report_dir.mkdir(parents=True, exist_ok=True)
    junit = report_dir / "junit.xml"

    with connect() as c, c.cursor() as cur:
        try:
            cur.execute("select ut.version from dual")
            utver = cur.fetchone()[0]
        except oracledb.DatabaseError as e:
            sys.exit(f"utPLSQL not available ({str(e).splitlines()[0]}). Install it first — "
                     "see references/running.md in the utplsql-unit-cases-generator skill.")
        cur.callproc("dbms_output.enable", [None])
        cur.execute("begin ut.run(:1, ut_junit_reporter()); end;", [args.suite])
        xml_text = _fetch_dbms_output(cur)
        junit.write_text(xml_text, encoding="utf-8")
        cov_xml = ""
        if args.coverage:
            try:
                cur.callproc("dbms_output.enable", [None])
                cur.execute("begin ut.run(:1, ut_coverage_cobertura_reporter()); end;", [args.suite])
                cov_xml = _fetch_dbms_output(cur)
                (report_dir / "coverage.xml").write_text(cov_xml, encoding="utf-8")
            except oracledb.DatabaseError:
                pass  # profiler unavailable — coverage is additive, never a gate

    summary = {"suite": args.suite, "utplsql": utver, "tests": 0, "passed": 0,
               "failures": 0, "errors": 0, "time": 0.0, "junit": str(junit),
               "cases": [], "coverage": {}}
    failures: list[str] = []
    try:
        root = ET.fromstring(xml_text)
        node = root if root.tag == "testsuites" else (root.find(".//testsuites") or root)
        summary["tests"] = int(node.get("tests", 0))
        summary["failures"] = int(node.get("failures", 0))
        summary["errors"] = int(node.get("errors", 0))
        summary["time"] = float(node.get("time", 0) or 0)
        for tc in root.iter("testcase"):
            fail = tc.find("failure")
            err = tc.find("error")
            bad = fail if fail is not None else err
            status = "pass" if bad is None else ("fail" if fail is not None else "error")
            msg = ""
            if bad is not None:
                msg = " ".join((bad.get("message") or bad.text or "").split())[:300]
                failures.append(f"{tc.get('classname','')}.{tc.get('name','')}: {msg}")
            # Per-test rows let phase ③ render a visual pass/fail table per context.
            summary["cases"].append({
                "classname": tc.get("classname", ""), "name": tc.get("name", ""),
                "status": status, "time": float(tc.get("time", 0) or 0), "message": msg})
    except ET.ParseError:
        sys.exit(f"Tests ran but JUnit XML did not parse (suite '{args.suite}' may not exist, or "
                 f"compile failed). See {junit}")
    summary["passed"] = summary["tests"] - summary["failures"] - summary["errors"]
    if cov_xml:
        summary["coverage"] = _parse_coverage(cov_xml)

    ok = summary["failures"] == 0 and summary["errors"] == 0
    pass_pct = (100.0 * summary["passed"] / summary["tests"]) if summary["tests"] else 0.0
    print(f"\nutPLSQL {utver}  |  suite: {args.suite}")
    print(f"  tests    [{_bar(pass_pct)}] {summary['passed']}/{summary['tests']} passed"
          f"  ({summary['failures']} failed, {summary['errors']} errored)")
    cov = summary.get("coverage") or {}
    if cov.get("overall_pct") is not None:
        print(f"  coverage [{_bar(cov['overall_pct'])}] {cov['overall_pct']}%")
    print(f"RESULT: {summary['passed']}/{summary['tests']} passed, "
          f"{summary['failures']} failed, {summary['errors']} errored  ({summary['time']:.3f}s)")
    for f in failures:
        print(f"  FAIL  {f}")
    print(f"junit:    {junit}")
    print("RUNTESTS_JSON " + json.dumps(summary))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="python-oracledb helper for utplsql-unit-cases-generator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify")
    c = sub.add_parser("compile"); c.add_argument("files", nargs="+")
    s = sub.add_parser("script"); s.add_argument("files", nargs="+")
    d = sub.add_parser("describe"); d.add_argument("names", nargs="+",
        help="table/view/object name(s), optionally OWNER.NAME — read-only DDL fetch")
    r = sub.add_parser("run")
    r.add_argument("suite")
    r.add_argument("--coverage", action="store_true")
    r.add_argument("--report-dir")
    args = ap.parse_args()
    return {"verify": cmd_verify, "compile": cmd_compile, "script": cmd_script,
            "describe": cmd_describe, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
