import unittest
from unittest.mock import Mock, patch

from app.browser import Chrome, COOKIE_DISMISS_SCRIPT, BrowserActionError
from app.server import make_handler


class CookieGuardTests(unittest.TestCase):
    def browser(self):
        chrome=Chrome('unused');chrome.session='fixture'
        chrome.cookie_guard_enabled=True;chrome.request=Mock(return_value={})
        chrome.on_activity=Mock()
        return chrome

    def test_banner_is_dismissed_before_action_and_after_navigation(self):
        chrome=self.browser()
        chrome.command('POST','/url',{'url':'https://student.iclicker.com/#/login'})
        calls=chrome.request.call_args_list
        self.assertEqual(calls[0].args[1],'/session/fixture/execute/sync')
        self.assertEqual(calls[0].args[2]['script'],COOKIE_DISMISS_SCRIPT)
        self.assertEqual(calls[1].args[1],'/session/fixture/url')
        self.assertEqual(calls[2].args[1],'/session/fixture/execute/sync')
        chrome.on_activity.assert_called_once()

    def test_auth_detection_and_typing_both_check_for_cookies_first(self):
        chrome=self.browser()
        for path in ('/execute/sync','/element/field/value','/element/join/click','/window'):
            chrome.request.reset_mock()
            chrome.command('POST',path,{})
            self.assertEqual(chrome.request.call_args_list[0].args[2]['script'],COOKIE_DISMISS_SCRIPT)
            self.assertEqual(chrome.request.call_args_list[1].args[1],'/session/fixture'+path)

    def test_dismissal_does_not_count_as_manual_input_or_recurse(self):
        chrome=self.browser();chrome.dismiss_cookie_popup()
        chrome.request.assert_called_once();chrome.on_activity.assert_not_called()

    def test_transient_navigation_context_retries_on_next_action(self):
        chrome=self.browser()
        chrome.request.side_effect=[BrowserActionError('context destroyed'),{},{}]
        chrome.command('POST','/url',{'url':'https://student.iclicker.com'})
        self.assertEqual(chrome.request.call_count,3)


class HTTPLoggingTests(unittest.TestCase):
    def handler(self):
        handler_type=make_handler(Mock(),Mock(),'unused',accounts=Mock(),profiles=Mock())
        return object.__new__(handler_type)

    def test_success_and_redirect_polling_are_debug_only(self):
        handler=self.handler()
        with patch('app.server.LOG') as log:
            for code in (200,204,303,304):handler.log_request(code)
            self.assertEqual(log.debug.call_count,4)
            log.info.assert_not_called();log.warning.assert_not_called()

    def test_failed_requests_remain_visible_without_paths_or_headers(self):
        handler=self.handler()
        with patch('app.server.LOG') as log:
            for code in (400,401,403,404,429,500,503):handler.log_request(code)
            self.assertEqual(log.warning.call_count,7)
            log.warning.assert_any_call('HTTP %s',503)
            handler.log_error('secret path %s','/private?token=secret')
            log.warning.assert_called_with('HTTP protocol error')
