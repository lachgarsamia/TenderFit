import logging
import time
import traceback
from datetime import datetime, timedelta, timezone

import psycopg

from tenderfit.config import settings
from tenderfit.db import Conn, connect, migrate
from tenderfit.ingest.client import FtsClient
from tenderfit.ingest.importer import SOURCE, incremental
from tenderfit.jobs import queue

log = logging.getLogger("tenderfit.worker")


def run_import_job(conn: Conn, payload: dict) -> dict:
    from tenderfit.changes.apply import pending_version_changes, record_status_changes
    out = incremental(conn, FtsClient(), backfill_days=payload.get("backfill_days", 14))
    out["status_changes"] = record_status_changes(conn)
    if pending_version_changes(conn) and not queue.pending(conn, "detect_changes"):
        queue.enqueue(conn, "detect_changes", lock_key="changes")
        conn.commit()
    return out


def run_assess_job(conn: Conn, payload: dict) -> dict:
    from tenderfit.assessment.pipeline import assess_lot
    from tenderfit.llm import default_llm
    aid = assess_lot(conn, payload["lot_id"], payload["profile_id"], default_llm(), reason=payload.get("reason"),
                     job_id=payload.get("_job_id"))
    return {"assessment_id": aid}


def run_daily_check(conn: Conn, payload: dict) -> dict:
    from tenderfit.profile.service import daily_check
    out = daily_check(conn, datetime.now(timezone.utc).date())
    for lot in out["lots"]:
        queue.enqueue(conn, "profile_change", {**lot, "facts": out["stale_facts"], "reason": "profile fact expired or overdue"},
                      lock_key=f"lot:{lot['lot_id']}")
    conn.commit()
    return out


def run_detect_changes(conn: Conn, payload: dict) -> dict:
    from tenderfit.changes.apply import process_pending
    from tenderfit.llm import default_llm
    return {"impacts": process_pending(conn, default_llm())}


def run_shadow_full(conn: Conn, payload: dict) -> dict:
    from tenderfit.changes.apply import shadow_full
    from tenderfit.llm import default_llm
    return shadow_full(conn, payload["impact_id"], default_llm())


def run_profile_change(conn: Conn, payload: dict) -> dict:
    from tenderfit.changes.apply import apply_profile_change
    from tenderfit.llm import default_llm
    aid = apply_profile_change(conn, payload["lot_id"], payload["profile_id"], payload["facts"], default_llm(),
                               payload.get("reason", "profile fact changed"), job_id=payload.get("_job_id"))
    return {"assessment_id": aid}


def run_simulation_agent(conn: Conn, payload: dict) -> dict:
    """A what-if question (Mode B), queued by the API with max_attempts=1: it runs once and is never retried, because a
    rerun would spend again. It writes only the simulation's own rows."""
    from tenderfit.llm import default_llm
    from tenderfit.simulation import agent, store
    try:
        out = agent.investigate(conn, payload["profile_id"], payload["simulation_id"], default_llm())
    except Exception:
        conn.rollback()
        if store.get(conn, payload["profile_id"], payload["simulation_id"])["status"] == "discarded":
            conn.rollback()
            return {"simulation_id": payload["simulation_id"], "outcome": "discarded while it was being investigated"}
        raise
    return {"simulation_id": payload["simulation_id"], "outcome": out["outcome"]}


def run_team_subagent(conn: Conn, payload: dict) -> dict:
    from tenderfit.agents.orchestrator import run_subagent
    return run_subagent(conn, payload)


HANDLERS = {"import": run_import_job, "assess": run_assess_job, "daily_check": run_daily_check,
            "detect_changes": run_detect_changes, "shadow_full": run_shadow_full, "profile_change": run_profile_change,
            "simulation_agent": run_simulation_agent, "team_subagent": run_team_subagent}


def schedule_daily_check(conn: Conn, now: datetime) -> int | None:
    if queue.pending(conn, "daily_check") or conn.execute(
            "SELECT 1 FROM job WHERE kind = 'daily_check' AND created_at > %s LIMIT 1", (now - timedelta(days=1),)).fetchone():
        return None
    job_id = queue.enqueue(conn, "daily_check")
    conn.commit()
    return job_id


def schedule_import(conn: Conn, now: datetime) -> int | None:
    if not settings.import_enabled or queue.pending(conn, "import"):
        return None
    wm = conn.execute("SELECT watermark FROM import_state WHERE source = %s", (SOURCE,)).fetchone()
    if wm and now - wm["watermark"] < timedelta(hours=settings.import_interval_hours):
        return None
    job_id = queue.enqueue(conn, "import", lock_key="import")
    conn.commit()
    return job_id


CHANGES_SPACING = timedelta(minutes=5)


def schedule_changes(conn: Conn, now: datetime) -> int | None:
    """Unfinished amendments are picked up again even when no import runs, with a pause so failures do not spin."""
    from tenderfit.changes.apply import pending_version_changes
    if queue.pending(conn, "detect_changes") or conn.execute(
            "SELECT 1 FROM job WHERE kind = 'detect_changes' AND created_at > %s LIMIT 1", (now - CHANGES_SPACING,)).fetchone():
        return None
    if not pending_version_changes(conn, respect_backoff=True):
        return None
    job_id = queue.enqueue(conn, "detect_changes", lock_key="changes")
    conn.commit()
    return job_id


def run_once(conn: Conn) -> bool:
    from tenderfit.assessment.pipeline import recover_stale_assessments
    from tenderfit.simulation.engine import recover_stale_simulations
    schedule_import(conn, datetime.now(timezone.utc))
    schedule_daily_check(conn, datetime.now(timezone.utc))
    schedule_changes(conn, datetime.now(timezone.utc))
    recover_stale_assessments(conn)
    recover_stale_simulations(conn)  # a simulation run whose process died; one still running is never touched
    job = queue.claim(conn)
    if not job:
        return False
    try:
        result = HANDLERS[job["kind"]](conn, {**job["payload"], "_job_id": job["id"]})
        queue.complete(conn, job["id"])
        log.info("job %s %s done: %s", job["id"], job["kind"], result)
    except Exception:
        conn.rollback()
        queue.fail(conn, job, traceback.format_exc())
        log.exception("job %s %s failed", job["id"], job["kind"])
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    while True:
        try:
            with connect() as conn:
                migrate(conn)
                while True:
                    if not run_once(conn):
                        time.sleep(10)
        except psycopg.OperationalError:
            log.exception("database connection lost; reconnecting")
            time.sleep(5)


if __name__ == "__main__":
    main()
