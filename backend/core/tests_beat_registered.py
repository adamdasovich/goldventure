"""Every task the beat schedule sends is known to a worker (2026-12-07).

A worker learns a task by importing its module: autodiscovery imports
core.tasks only, so each core/tasks_*.py is imported at the end of it (or by
core.apps). core.tasks_resources was not, and the nightly resource
extraction beat sent at 3:20 AM on 2026-12-07 was dropped as unregistered.
"""
from django.conf import settings
from django.test import SimpleTestCase


class BeatTasksRegisteredTests(SimpleTestCase):
    def test_every_beat_task_is_registered(self):
        import core.tasks  # noqa: F401  the worker's own import
        from config.celery import app

        app.loader.import_default_modules()
        missing = sorted({entry['task'] for entry in settings.CELERY_BEAT_SCHEDULE.values()
                          if entry['task'] not in app.tasks})
        self.assertEqual(missing, [])

    def test_every_routed_task_is_registered(self):
        import core.tasks  # noqa: F401
        from config.celery import app

        app.loader.import_default_modules()
        routes = getattr(settings, 'CELERY_TASK_ROUTES', {}) or {}
        missing = sorted(name for name in routes if '*' not in name and name not in app.tasks)
        self.assertEqual(missing, [])
