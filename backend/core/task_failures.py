"""
The on_failure handler of the Celery tasks, in a module of its own
(2026-12-08): core.tasks imports every core/tasks_*.py at its end, so a task
module that took this from core.tasks made a cycle (tasks_financials ->
core.tasks -> tasks_circulars -> tasks_financials) and any process that
imported tasks_financials first failed. core.tasks re-exports it.
"""
import logging

# The logger the handler always wrote under, so log filters keep matching.
logger = logging.getLogger('core.tasks')


def log_task_failure(self, exc, task_id, args, kwargs, einfo):
    """
    Handler for permanent task failures (after all retries exhausted).
    Logs detailed information for debugging and monitoring.

    This serves as a 'dead letter queue' alternative - logging failed tasks
    so they can be investigated and potentially reprocessed manually.
    """
    logger.error(
        f"TASK PERMANENTLY FAILED: {self.name}\n"
        f"  Task ID: {task_id}\n"
        f"  Args: {args}\n"
        f"  Kwargs: {kwargs}\n"
        f"  Exception: {exc}\n"
        f"  Traceback: {einfo}",
        extra={
            'task_name': self.name,
            'task_id': task_id,
            'task_args': str(args),
            'task_kwargs': str(kwargs),
            'exception_type': type(exc).__name__,
            'exception_message': str(exc),
        }
    )

    # Optionally store failed tasks in database for later review
    try:
        from .models import FailedTaskLog
        FailedTaskLog.objects.create(
            task_name=self.name,
            task_id=task_id,
            args=str(args),
            kwargs=str(kwargs),
            exception_type=type(exc).__name__,
            exception_message=str(exc),
            traceback=str(einfo),
        )
    except Exception as e:
        # FailedTaskLog model may not exist yet - just log to file
        logger.warning(f"Could not log failed task to database: {e}")
