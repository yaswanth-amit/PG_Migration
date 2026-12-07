"""Final steps: SQL files in config/final_steps that run on the target AFTER every table has been loaded.

They fill values that no source column holds but that the live aggregation derives from other tables, for example
the parts of an hour (the sum of its cycles) or a whole day (the sum of its shifts). A file starts with a line
    -- requires: table_a, table_b
naming the mapped tables that must be migrated (in this run, or completed by an earlier real run); a step whose tables are
not all there is skipped and reported. Files run in file-name order. Every step may be repeated: it updates what is
there and adds what is missing. A rehearsal runs the steps inside its transaction and rolls them back with everything else.
"""
import re
from dataclasses import dataclass
from pathlib import Path

STEPS_DIR = Path(__file__).resolve().parent.parent / "config" / "final_steps"
REQUIRES = re.compile(r"^\s*--\s*requires\s*:\s*(.+)$", re.IGNORECASE)


@dataclass
class FinalStep:
    name : str                      # the file name without .sql
    requires : list[str]
    sql : str


@dataclass
class StepOutcome:
    name : str
    status : str = "pending"        # completed, skipped, failed
    rows : int = 0
    error : str | None = None


def load_final_steps(directory : Path = STEPS_DIR) -> list[FinalStep]:
    steps = []
    for path in sorted(Path(directory).glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        requires : list[str] = []
        for line in text.splitlines():
            found = REQUIRES.match(line)
            if found:
                requires = [t.strip() for t in found.group(1).split(",") if t.strip()]
                break
        if not requires:
            raise ValueError(f"{path.name}: the first lines must say '-- requires: <mapped table>, ...'.")
        steps.append(FinalStep(name=path.stem, requires=requires, sql=text))
    return steps


def run_final_steps(tgt_conn , steps : list[FinalStep] , done : set[str] , real : bool , log , describe_error) -> list[StepOutcome]:
    """Run the steps whose tables are all in `done`. A failing step is reported and the next one still runs."""
    outcomes = []
    for step in steps:
        outcome = StepOutcome(name=step.name)
        outcomes.append(outcome)
        missing = [t for t in step.requires if t not in done]
        if missing:
            outcome.status = "skipped"
            outcome.error = f"not run: {', '.join(missing)} not migrated"
            log.warning("final step %s: %s", step.name, outcome.error)
            continue
        try:
            if real:
                tgt_conn.commit()
                cursor = tgt_conn.execute(step.sql)
                outcome.rows = max(cursor.rowcount, 0)
                tgt_conn.commit()
            else:
                with tgt_conn.transaction():
                    cursor = tgt_conn.execute(step.sql)
                    outcome.rows = max(cursor.rowcount, 0)
            outcome.status = "completed"
            log.info("final step %s: %d rows written%s", step.name, outcome.rows, "" if real else " (rehearsal, rolled back)")
        except Exception as e:                    # noqa: BLE001 - report it, then go on with the next step
            if real:
                tgt_conn.rollback()
            outcome.status, outcome.error = "failed", describe_error(e)
            log.error("final step %s failed: %s", step.name, outcome.error)
    return outcomes
