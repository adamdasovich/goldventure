"""
Every task module, and the commands that start from one, imports in a fresh
process whatever is imported first (2026-12-08). core.tasks imports each
core/tasks_*.py at its end; tasks_financials took log_task_failure from
core.tasks, so a process that imported tasks_financials first met
tasks_circulars half-way through it and failed ("cannot import name
'DEFAULT_CONFIG' from partially initialized module"): apply_financial_decisions
and reclassify_financial_documents had not run since 2026-11-29. Workers were
not touched (autodiscovery imports core.tasks first).
"""

import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parent.parent
FIRST_IMPORTS = (
    'core.tasks_financials',
    'core.tasks_circulars',
    'core.management.commands.apply_financial_decisions',
    'core.management.commands.reclassify_financial_documents',
    'core.management.commands.requeue_audit_reverted_financials',
)


class ImportOrderTests(SimpleTestCase):
    def test_each_module_imports_first_in_a_fresh_process(self):
        env = dict(os.environ, DJANGO_SETTINGS_MODULE=settings.SETTINGS_MODULE, PYTHONUTF8='1')
        code = ('import sys, importlib, django; django.setup(); '
                'importlib.import_module(sys.argv[1]); print("ok")')
        for module in FIRST_IMPORTS:
            with self.subTest(module=module):
                done = subprocess.run([sys.executable, '-c', code, module], cwd=BACKEND, env=env,
                                      capture_output=True, text=True, timeout=180)
                self.assertEqual(done.returncode, 0, done.stderr[-1500:])
                self.assertIn('ok', done.stdout)
