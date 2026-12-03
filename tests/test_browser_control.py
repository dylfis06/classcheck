"""Dashboard browser-control requests: validation, manual-control hold and proxy timeouts."""
import queue
import tempfile
import unittest
from concurrent.futures import Future, TimeoutError as FutureTimeout
from unittest.mock import Mock, patch

from app.browser import BrowserService


class BrowserControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = BrowserService(Mock(), self.temp.name)

    def test_unknown_and_internal_actions_are_rejected_before_queueing(self):
        for data in ({'action': 'dance'}, {'action': 'class_changed'}, {}):
            with self.assertRaises(ValueError):
                self.service.submit(data)
        self.assertTrue(self.service.commands.empty())
        self.assertEqual(self.service.interactive_until, 0)

    def test_rejected_input_does_not_pause_automation(self):
        service = self.service
        service.driver = Mock()
        service.driver.input.side_effect = ValueError('Invalid click coordinates.')
        future = Future()

        def get(timeout):
            if service.stopped.is_set():
                raise queue.Empty
            service.stopped.set()
            return {'action': 'click', 'x': -1, 'y': 5}, future

        with patch.object(service.commands, 'get', side_effect=get), patch.object(service, 'apply_current_location'):
            service.run()
        with self.assertRaises(ValueError):
            future.result(0)
        self.assertEqual(service.interactive_until, 0)

    def test_slow_running_action_answers_before_cloudflare_timeout(self):
        running = Mock()
        running.result.side_effect = FutureTimeout
        running.cancel.return_value = False
        with patch('app.browser.Future', return_value=running):
            result = self.service.submit({'action': 'run_test', 'class_id': 'x'})
        self.assertTrue(result['ok'])
        self.assertIn('Still working', result['message'])
        self.assertLess(running.result.call_args.kwargs['timeout'], 100)

    def test_action_that_never_started_is_cancelled_not_replayed(self):
        queued = Mock()
        queued.result.side_effect = FutureTimeout
        queued.cancel.return_value = True
        with patch('app.browser.Future', return_value=queued), self.assertRaises(FutureTimeout):
            self.service.submit({'action': 'text', 'text': 'secret'})
        queued.cancel.assert_called_once()


if __name__ == '__main__':
    unittest.main()
