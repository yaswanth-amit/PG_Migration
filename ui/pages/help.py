"""The Help page: how to use the tool properly, in plain words. Written for the Field Engineer; a Developer also gets the
sections about the table choice, the settings and the command line. The text lives in sections() so it can be tested."""
import streamlit as st

STEPS = """
1. **Sign in** with your role, then **connect** the two databases (SQL Server on the left, PostgreSQL on the right) and press
   *Test connection*. Passwords stay in memory; they are never saved.
2. On **🚀 Migrate**, open **Check this PC and the databases before a run** and press *Run the checks*. Fix every ❌. A ⚠️ is a
   warning you can read and accept. A real run does the same checks first and refuses to start when one fails.
3. Look at the plan on the left: which tables will run, and which are skipped (already in the target, or an empty source).
4. In the **Start** card type the **exact name of the target database** and press **Start migration**.
5. Watch **📡 Live progress**. When it finishes, the **Result check** says whether the migration is 100% complete.
"""

BEFORE = """
- **A real migration changes the target database and keeps the data.** It needs testing and your normal change-control approval first.
- Make sure the DBA has a **backup** of the target. Restoring it is the only full way back after a real run.
- **Nobody should write to the migrated target tables** while it runs (another program, a service, a manual load).
- **Only one migration at a time** on a target. A second start is refused.
- Close heavy programs on this PC. A weak PC works with smaller chunks, but a free PC is faster.
- Keep this PC on and connected to both servers. You may close the browser tab: the run goes on and the page picks it up again.
"""

WHILE = """
- **Live progress** shows each table, its rows, the stage (extract, transform, load, record) and the windows of big tables.
- A big table is loaded in **windows** (a period of time, for example a month). Each window is one safe step: if it fails nothing of it is kept.
- **Stop after the current window**: the run finishes the window it is in, then stops cleanly. Everything finished so far stays.
  Use this when you need the PC or the servers back. Start again later and it continues where it stopped.
- **Stop immediately** (inside *Stop immediately*): ends the run at once and the database rolls back the open window. Use it only
  if the gentle stop does not work.
- Do **not** start a second run, restart the PC, or change the databases while a run is going.
"""

RESULT = """
| Status | What it means | What to do |
|---|---|---|
| **Completed** | Every row of the table was loaded. | Nothing. |
| **Completed with exceptions** | Most rows were loaded; some were **held back** with a reason (nothing is dropped silently). | Open *Why rows were held back* and send the support package if the number is large. |
| **Failed** | The table stopped with an error. Tables that need it are **Blocked**. | Read the message, fix the cause, press Start again: finished windows are not repeated. |
| **Cancelled** | You stopped the run. | Start again when ready. |
| **Skipped / not in source** | Nothing to do: already migrated, or the source has no such table or no rows. | Nothing. |

The **Result check** compares what the source holds with what was read, loaded and held back. If it is not 100%, do not change
anything, download the **support package (.zip)** and send it to the migration team.
"""

PROBLEMS = """
| What you see | Likely cause | What to do |
|---|---|---|
| *Another migration is already running on this target database* | A run from another page, PC or the command line. | Wait for it to finish. Do not start a second one. |
| A pre-flight check shows ❌ | A missing driver, table, schema or right, or a wrong database. | Read the message next to it. Most name the fix. Ask your DBA for rights or schemas. |
| *The target has no 'migration' schema* | The tracking schema was not created. | Ask the DBA to run `sql/migration_schema.sql`. |
| *… is in use by another session. Nothing was changed* | Another program holds the table. | Stop that program, then Start again. |
| SQL Server *insufficient memory* (802), a deadlock, a lock timeout | The source server is busy. The tool tries again 3 times by itself. | If it still fails: free memory on the SQL Server PC, then Start again. It continues. |
| *The run stopped before it started* | A setting or a login problem. | Open *Output of the last start* (developer) or send the message to the migration team. |
| The Stop button is missing | The run is still starting, or it has finished. | Wait a few seconds. It shows for every running run. |
"""

FILES = """
- **Logs:** the `logs` folder (one file per run, no row values, no passwords).
- **Held-back rows:** `reports/<table>_exceptions.csv`, with a reason for each row.
- **History:** every run, table and window is recorded in the target database (`migration.*`). A Developer sees it on *🕘 History*.
"""

DEVELOPER_TABLES = """
- Choose tables on **🚀 Migrate**. The **Schema** list only filters what you see; ticked tables stay ticked.
  *Select all* and *Clear* act on the tables shown. A table's parent tables are added when needed.
- **Window options:** *Days per window* (0 = logical months, recommended), *Only the first N windows* (0 = all) and *Resume*
  (skip windows an earlier run finished). A window with no rows in the source or the target is skipped automatically.
- **Limit the date range** applies to every table loaded in windows.
- Rerunning a windowed table with *Resume* off is allowed when an earlier run of this tool loaded part of it: each window deletes
  its own dates and loads them again. Rows no window would delete (other dates) stop the run until they are cleared.
"""

DEVELOPER_SETTINGS = """
Set in the `.env` file or the environment (all optional; see `.env.example`):

| Setting | Effect |
|---|---|
| `MIGRATION_BATCH_SIZE` | Rows per chunk (1,000 to 1,000,000). Without it the size follows the free memory. |
| `MIGRATION_PROFILE` | `auto`, `low` (old PC, small chunks) or `standard`. |
| `MIGRATION_RETRY_ATTEMPTS`, `MIGRATION_RETRY_WAIT_S` | Tries in all and the first wait (seconds) for a transient error. |
| `MIGRATION_MAX_HELD_BACK_PERCENT` | Stop a table above this share of held-back rows. Off by default. |
| `MIGRATION_COUNT_WORKERS` | Connections that count the source tables on the page. Default 1. |
| `MIGRATION_SOURCE_QUERY_TIMEOUT_S` | Longest a source query may run (0 = no limit). |
| `MIGRATION_LOCK_TIMEOUT_S`, `MIGRATION_STATEMENT_TIMEOUT_S`, `MIGRATION_IDLE_TX_TIMEOUT_S` | Target session limits. |
"""

DEVELOPER_COMMANDS = """
```
python main.py preflight                      # check this PC and both databases (read-only)
python main.py plan --tables all              # order of the tables, no database used
python main.py run --tables autodata          # a REHEARSAL by default: everything is rolled back
python main.py run --mode real --confirm-target <target database> --progress-file logs/progress_x.json
python main.py check-masters                  # ids the aggregate tables use that the masters lack (read-only)
```
Exit codes of `run`: 0 done, 1 failed, 2 bad request, 3 no tracking schema, 4 another run is going, 5 stopped, 6 pre-flight failed.
"""


def sections(dev : bool) -> list[tuple[str, str]]:
    """(title, markdown) of every Help section for this role, in reading order."""
    found = [("How to migrate, step by step", STEPS),
             ("Before you press Start", BEFORE),
             ("While it runs, and how to stop it", WHILE),
             ("Reading the result", RESULT),
             ("When something goes wrong", PROBLEMS),
             ("Where the logs and reports are", FILES)]
    if dev:
        found += [("Developer: choosing tables and windows", DEVELOPER_TABLES),
                  ("Developer: settings", DEVELOPER_SETTINGS),
                  ("Developer: command line", DEVELOPER_COMMANDS)]
    return found


def render(ctx) -> None:
    st.markdown("### Help")
    st.caption("How to use this tool properly. Open a section. If something is not covered here, send the message and the support "
               "package to the migration team.")
    for position, (title, text) in enumerate(sections(ctx.dev)):
        with st.expander(title, expanded=position == 0):
            st.markdown(text)
