import threading
import time
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools import config


@tagged("post_install", "-at_install")
class TestCronWaktu(TransactionCase):
    """ir.cron._commit_progress tiruan Odoo 19: sisa waktu cron dihitung dari awal job dan batas waktu Odoo."""

    def _remaining(self, start=None, cron_limit=120, real_limit=120, thread_start=None):
        cron = self.env["ir.cron"]
        if start is not None:
            cron = cron.with_context(coretax_cron_start=start)
        limits = {"limit_time_real_cron": cron_limit, "limit_time_real": real_limit}
        # commit dilarang di dalam uji; start_time thread dipasang server cron mode threaded
        with patch.object(self.env.cr, "commit") as commit, patch.dict(config.options, limits), \
                patch.object(threading.current_thread(), "start_time", thread_start, create=True):
            remaining = cron._commit_progress(1, remaining=3)
        commit.assert_called_once()
        return remaining

    def test_outside_cron_is_unbounded(self):
        self.assertEqual(self._remaining(), float("inf"))

    def test_counts_down_from_job_start(self):
        self.assertAlmostEqual(self._remaining(start=time.time() - 50), 70, delta=5)

    def test_falls_back_to_limit_time_real(self):
        self.assertAlmostEqual(self._remaining(start=time.time() - 30, cron_limit=-1, real_limit=100), 70, delta=5)

    def test_without_limit_is_unbounded(self):
        self.assertEqual(self._remaining(start=time.time() - 30, cron_limit=0, real_limit=0), float("inf"))

    def test_earlier_thread_start_wins(self):
        now = time.time()
        self.assertAlmostEqual(self._remaining(start=now - 10, thread_start=now - 100), 20, delta=5)

    def test_never_negative(self):
        self.assertEqual(self._remaining(start=time.time() - 500), 0)

    def test_callback_records_job_start(self):
        seen = {}

        def run(actions):
            seen["start"] = actions.env.context.get("coretax_cron_start")

        cron = self.env.ref("coretax_integration.ir_cron_coretax_send")
        before = time.time()
        with patch.object(type(self.env["ir.actions.server"]), "run", run):
            cron._callback(cron.name, cron.ir_actions_server_id.id, cron.id)
        self.assertTrue(before <= seen["start"] <= time.time())
