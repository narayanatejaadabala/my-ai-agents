# my-ai-agents

My personal Claude Code agents and skills, published as a **plugin marketplace**. Each agent lives
in its own folder under [`plugins/`](plugins/) and installs independently.

## Install

In Claude Code, add this repo as a marketplace once:

```
/plugin marketplace add narayanatejaadabala/my-ai-agents
```

Then install whichever plugin you want:

```
/plugin install plsql-testing@my-ai-agents
/plugin install utplsql-unit-cases-generator@my-ai-agents
```

Later, pick up new agents and updates with:

```
/plugin marketplace update my-ai-agents
```

You can also browse and install interactively by running `/plugin` with no arguments.

> Cloning the repo by hand is not required — `/plugin marketplace add` fetches it for you. If you
> did clone it and want to use it from disk, point the same command at the local path instead of
> the GitHub slug.

## Available plugins

| Plugin | Command | What it does |
|--------|---------|--------------|
| [`plsql-testing`](plugins/plsql-testing/) | `/plsql-test <OBJECT>` | Full 3-phase pipeline: analyze & propose refactors → generate a characterization suite → compile, run, and report coverage |
| [`utplsql-unit-cases-generator`](plugins/utplsql-unit-cases-generator/) | `/utplsql-unit-cases-generator <OBJECT>` | Write-only: generates the same suite plus a report, and never compiles, runs, or refactors anything |

Both target **Oracle PL/SQL** with [utPLSQL](https://www.utplsql.org/) v3, share the same `test/`
layout and authoring conventions, and are **characterization-first**: tests assert what the code
does *today*, quirks included, so a later refactor that changes behavior goes red.

They're independent installs — take the full pipeline, the write-only generator, or both.

### `plsql-testing` — the 3-phase pipeline

A guided, gated conversation: repo → object → verify utPLSQL → confirm a disposable database, then
three subagents with **a user gate between each**.

| Phase | Subagent | Produces | Gate |
|-------|----------|----------|------|
| ① | `plsql-refactor` | `test/reports/<T>.refactor.md` + `.json` — findings by severity, testability blockers, whether the unit COMMITs | you pick which diffs to apply; the **command** applies + compiles them |
| ② | `plsql-test-gen` | `test/suites/ut_<t>.pks/.pkb` (+ fixtures) — characterization suite, uncertain values tagged `-- VERIFY:` | you review the files |
| ③ | `plsql-test-runner` | `test/reports/consolidated.md` — visual report: pass-rate + coverage bars, per-test table, refactor block | results presented |

Phases are dependent: ①'s `transactionControl` tells ② whether to use `--%rollback(manual)`; ②'s
`-- VERIFY:` tags tell ③ which guessed values to confirm on the real database. Phase ① **only
proposes** diffs — `src/` is never touched without explicit per-diff approval, and phase ③ never
edits a test to make it pass.

### `utplsql-unit-cases-generator` — write-only

Same conventions, single phase, and it **never** compiles, runs, or refactors. Generation needs no
database, no utPLSQL install, and no privileges, so it works anywhere — including with no
connectivity to the target. Its deliverable is `test/reports/<OBJECT>.testgen.md`: coverage table,
test inventory, every `-- VERIFY:` value it wasn't sure about, what it left uncovered and why, and
observations about transaction control — as observations, never as proposed diffs.

## Requirements

Generation needs nothing but your PL/SQL source repo.

Everything database-touching is pure **`python-oracledb`** (thin mode) — **no SQLcl, no JDK, no
Oracle client, no admin rights**:

```bash
python -m pip install --user oracledb
```

Point your repo at a database with `.claude/connection.json` → `{ "backend": "oracledb" }` and a
**gitignored** `.claude/db-credentials.local.json` → `{ "user", "password", "dsn" }`. The `dsn` is
either `host:port/service` or a full TLS descriptor.

> The runner finds credentials by walking **up from the current working directory**, so commands
> are run with the target repo root as cwd.

If utPLSQL isn't installed on the database yet, each plugin ships a python-only installer:

```bash
git clone https://github.com/utPLSQL/utPLSQL.git
python plugins/plsql-testing/scripts/install_utplsql.py --source utPLSQL/source
```

It needs `CREATE ANY CONTEXT` (utPLSQL's installer hard-requires it and accepts no lesser grant),
plus `EXECUTE` on `DBMS_CRYPTO` and `DBMS_LOCK` — without the last one, the output-buffer type
bodies compile INVALID while `ut.version` still resolves, which fails confusingly later. The
installer recompiles at the end and reports the invalid count; it should be **0**.

## Safety

- `src/` is only ever modified by phase-① diffs **you explicitly approve**. The write-only plugin
  never touches it at all.
- Generation performs **zero** database writes — its only possible DB call is a read-only
  `describe` to learn a dependency table's shape.
- Running writes: it compiles `CREATE OR REPLACE` objects and seeds `INSERT` rows (auto-rolled back
  by utPLSQL). Everything else — `DROP`, `TRUNCATE`, `DELETE`, `ALTER`, bare `CREATE TABLE` — is
  **blocked by the backend** before it reaches the database.
- Use a disposable database: a cloned PDB, a container, or a throwaway cloud instance. Never
  production.

## Repo layout

```
.claude-plugin/marketplace.json     the marketplace catalog
plugins/
  plsql-testing/                    plugin — 3-phase pipeline
    .claude-plugin/plugin.json
    agents/ commands/ references/ skills/ scripts/
  utplsql-unit-cases-generator/     plugin — write-only generator
    .claude-plugin/plugin.json
    agents/ references/ skills/ scripts/
```

Each plugin is **self-contained** — it carries its own `references/` and `scripts/` so it works
when installed alone. That means `references/basics.md`, `references/authoring.md`,
`references/running.md` and the two scripts are byte-identical copies in both plugins: **a change
to one must be applied to the other.**

## Adding another agent

1. Create `plugins/<your-agent>/` with a `.claude-plugin/plugin.json` (`name`, `description`).
2. Add `agents/`, `skills/`, `commands/`, `scripts/` as needed. Reference bundled files with
   `${CLAUDE_PLUGIN_ROOT}/...` so paths resolve wherever it's installed — never absolute paths.
3. Append an entry to `.claude-plugin/marketplace.json` (`name` + `source` matching the folder
   name; `pluginRoot` is already `./plugins`).
4. Push. Users get it with `/plugin marketplace update my-ai-agents`.
