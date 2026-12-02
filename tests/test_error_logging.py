"""Background loops log unexpected faults without flooding the container log."""
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.browser import BrowserService
from app.profiles import UserRuntime
from app.webhooks import Webhooks


def scripted(outcomes, stop):
    """Raise or return each outcome in turn; stop the loop after the last one."""
    def step():
        outcome = outcomes.pop(0)
        if not outcomes:
            stop.set()
        if outcome:
            raise outcome
    return step


class ErrorLoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_browser_worker_logs_one_traceback_for_repeated_faults(self):
        service = BrowserService(Mock(), self.temp.name, factory=lambda profile: Mock())
        fault = scripted([RuntimeError('unavailable')] * 3, service.stopped)
        with patch.object(service.commands, 'get', side_effect=queue.Empty), \
                patch.object(service, 'check_auth'), patch.object(service, 'update'), \
                patch.object(service, 'cleanup_course', side_effect=RuntimeError('first fault')), \
                patch.object(service, 'process_unavailable', side_effect=fault), \
                self.assertLogs('classcheck.browser', 'ERROR') as logs:
            service.run()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(service.status['state'], 'unavailable')

    def test_scheduler_fault_logged_once_per_incident(self):
        store = Mock()
        store.settings.return_value = {'automatic_join': False, 'paused': False}
        scheduler = Mock(error=None)
        runtime = UserRuntime(self.temp.name, store=store, scheduler=scheduler, browser=Mock(), username='alice')
        scheduler.tick.side_effect = scripted([RuntimeError('a'), RuntimeError('b'), None, RuntimeError('c')], runtime.stopped)
        with patch.object(runtime.stopped, 'wait'), self.assertLogs('classcheck.profiles', 'ERROR') as logs:
            runtime.run()
        self.assertEqual(len(logs.records), 2)
        self.assertIn('alice', logs.output[0])
        self.assertEqual(scheduler.error, 'Profile scheduler error; check container logs.')

    def test_copy_worker_fault_logged_once_per_incident(self):
        hooks = Webhooks(Path(self.temp.name))
        flush = scripted([RuntimeError('a'), RuntimeError('b'), None, RuntimeError('c')], hooks.stopped)
        with patch.object(hooks, 'flush', side_effect=flush), patch.object(hooks.stopped, 'wait'), \
                self.assertLogs('classcheck.webhooks', 'ERROR') as logs:
            hooks.run()
        self.assertEqual(len(logs.records), 2)


if __name__ == '__main__':
    unittest.main()
