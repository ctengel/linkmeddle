"""Exercise #199 without claiming jobs from a live API."""
import signal
from contextlib import ExitStack
import unittest
from unittest.mock import patch

from lmdb import job_runner as runner


@unittest.skipUnless(hasattr(signal, "SIGUSR1"), "requires SIGUSR1")
class WorkerStopTests(unittest.TestCase):
    def setUp(self):
        # If signal registration regresses, never terminate the test process.
        previous = signal.signal(signal.SIGUSR1, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGUSR1, previous)
        self.job = {"run_id": "one", "download": False}
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.space = stack.enter_context(patch.object(runner, "enough_free_space", return_value=True))
        self.claim = stack.enter_context(patch.object(runner, "claim_job", side_effect=[self.job, None]))
        self.run_job = stack.enter_context(patch.object(runner, "initiate_job", return_value=True))
        self.sleep = stack.enter_context(patch.object(runner.time, "sleep"))
        self.report = stack.enter_context(patch.object(runner, "report_failure"))

    def stop(self, *args):
        signal.raise_signal(signal.SIGUSR1)
        return True

    def test_stop_before_claim(self):
        self.space.side_effect = self.stop
        self.assertEqual(runner.main([]), 0)
        self.claim.assert_not_called()

    def test_stop_during_claim(self):
        def claim(*args):
            self.stop()
            return self.job if self.claim.call_count == 1 else None

        self.claim.side_effect = claim
        self.assertEqual(runner.main([]), 0)
        self.run_job.assert_called_once_with(runner.LINKMEDDLE_PLAPI, self.job, runner.WORKER)
        self.claim.assert_called_once()
        self.sleep.assert_not_called()

    def test_stop_during_job(self):
        self.run_job.side_effect = self.stop
        self.assertEqual(runner.main([]), 0)
        self.claim.assert_called_once()
        self.sleep.assert_not_called()
        self.assertEqual(signal.getsignal(signal.SIGUSR1), signal.SIG_IGN)

    def test_stop_during_crashing_job(self):
        def crash(*args):
            self.stop()
            raise RuntimeError("test crash")

        self.run_job.side_effect = crash
        with self.assertWarnsRegex(UserWarning, "test crash"):
            self.assertEqual(runner.main([]), 1)
        self.report.assert_called_once_with(runner.LINKMEDDLE_PLAPI, self.job, runner.WORKER)
        self.claim.assert_called_once()
        self.sleep.assert_not_called()

    def test_stop_during_pause(self):
        self.sleep.side_effect = self.stop
        self.assertEqual(runner.main([]), 0)
        self.claim.assert_called_once()

    def test_restore_handler_after_error(self):
        self.claim.side_effect = RuntimeError("claim failed")
        with self.assertRaisesRegex(RuntimeError, "claim failed"):
            runner.main([])
        self.assertEqual(signal.getsignal(signal.SIGUSR1), signal.SIG_IGN)

    def test_normal_loop(self):
        self.assertEqual(runner.main([]), 0)
        self.assertEqual(self.claim.call_count, 2)
        self.sleep.assert_called_once_with(runner.SUCCESS_PAUSE_SECONDS)
