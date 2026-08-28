"""Exact RQ and optional Modal child cancellation helpers."""

from __future__ import annotations

import logging

from rq.command import send_stop_job_command
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus

from src.queue import get_redis

logger = logging.getLogger(__name__)


def cancel_rq_job(run_id: str, rq_job_id: str | None) -> str:
    if not rq_job_id:
        return "missing"
    redis = get_redis()
    try:
        job = Job.fetch(rq_job_id, connection=redis)
    except NoSuchJobError:
        return "missing"
    status = job.get_status(refresh=True)
    if status == JobStatus.STARTED:
        logger.info("RQ_STOP_REQUESTED operation_run_id=%s rq_job_id=%s", run_id, rq_job_id)
        send_stop_job_command(redis, rq_job_id)
        return "stop_requested"
    if status in {JobStatus.QUEUED, JobStatus.DEFERRED, JobStatus.SCHEDULED, JobStatus.CREATED}:
        logger.info("RQ_CANCEL_REQUESTED operation_run_id=%s rq_job_id=%s", run_id, rq_job_id)
        job.cancel()
        return "canceled"
    return str(status)


def cancel_modal_call(run_id: str, modal_call_id: str | None) -> str:
    if not modal_call_id:
        return "missing"
    import modal

    logger.info(
        "MODAL_CANCEL_REQUESTED operation_run_id=%s modal_call_id=%s", run_id, modal_call_id
    )
    modal.FunctionCall.from_id(modal_call_id).cancel()
    return "cancel_requested"

