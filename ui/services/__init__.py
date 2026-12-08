"""Everything the Streamlit pages need that is not drawing. One module per concern; this package re-exports them all, so
pages keep writing `services.fetch_status()`. No row values are ever read or shown: tracking tables hold counts, names and times.

common    constants, offline switch        database  migration.* tracking reads     catalog   source/target structure, row counts
launch    connection info, start a run     progress  live progress file             files     log tails, exception files
display   labels, table rows, run plan
"""
from ui.services.common import (  # noqa: F401
    BASE_DIR,
    DONE_STATUSES,
    FINISHED,
    NOT_IN_SOURCE,
    is_offline)
from ui.services.database import (  # noqa: F401
    fetch_events,
    fetch_runs,
    fetch_status,
    fetch_table_runs,
    fetch_windows,
    mark_running_as_stopped,
    query,
    running_runs)
from ui.services.catalog import (  # noqa: F401
    SOURCE_CATALOG_SQL,
    SOURCE_COLUMNS_SQL,
    SOURCE_PK_SQL,
    SOURCE_ROWS_SQL,
    TARGET_CATALOG_SQL,
    fetch_pair_keys,
    fetch_row_counts,
    fetch_source_catalog,
    fetch_source_columns,
    fetch_source_range,
    fetch_target_catalog,
    fetch_target_columns,
    fetch_target_schemas,
    range_has_data,
    source_type_text)
from ui.services.launch import (  # noqa: F401
    build_run_command,
    connection_info,
    launch_run,
    run_environment)
from ui.services.progress import (  # noqa: F401
    RUN_PHASES,
    STALE_SECONDS,
    TABLE_STAGES,
    fmt_duration,
    fmt_int,
    is_active,
    latest_progress_path,
    new_progress_path,
    pid_is_running,
    read_progress,
    summarize_progress)
from ui.services.files import (  # noqa: F401
    read_exceptions_file,
    tail_log,
    tail_text)
from ui.services.display import (  # noqa: F401
    ATTENTION,
    CONTINUE,
    MIGRATE,
    SKIP,
    STATUS_LABELS,
    mapping_table_rows,
    plan_tables,
    status_label,
    window_progress)
