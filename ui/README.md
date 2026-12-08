# ui/ : the Streamlit page

`ui_app.py` (project root) decides which screen to draw. This folder holds everything else; no data processing here.

| Layer | Files | Rule |
|---|---|---|
| **Screens** | `pages/login.py`, `connect.py`, `migrate.py`, `live.py`, `result.py`, `history.py`, `mapping.py`, `header.py` | draw only; one `render(ctx)` each |
| **Page logic (pure)** | `context.py` (what the main screen knows), `session.py`, `conn_form.py`, `completion.py` (100% check), `run_watch.py`, `schema_view.py` + `draft_rules.py` (Schema Mapping) | no Streamlit calls where possible, so they are unit tested |
| **Database / process access** | `services/` (see below) | read-only reads, and starting `main.py` as a separate process |
| **Look** | `components.py` (HTML/CSS strings) | plain functions that return strings |

`services/` modules (re-exported by `ui/services/__init__.py`, so pages write `services.fetch_status()`):
`common` (constants, offline switch) · `database` (migration.* reads) · `catalog` (source/target structure, row counts) · `launch` (connection info, start a run) ·
`progress` (live progress file) · `files` (log tails, exception files) · `display` (labels, table rows, the run plan).

Tests set `PG_MIGRATION_UI_OFFLINE=1` so no page touches a database. Add a page: see [docs/DEVELOPER_GUIDE.md](../docs/DEVELOPER_GUIDE.md).
