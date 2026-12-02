import unittest
from unittest.mock import Mock,patch

from app.browser import Chrome,COURSES,LOGIN,ELEMENT,authentication_state
from test_browser import FIXTURE_COURSES


def page(url,heading='',checked=False,login=False):
    return {'url':url,'heading':heading,'checkedIn':checked,'login':login}


class ExistingSessionTests(unittest.TestCase):
    def browser(self,snapshot):
        browser=Chrome('unused')
        browser.snapshot=Mock(return_value=snapshot)
        browser.navigate=Mock();browser.set_location=Mock();browser.command=Mock()
        browser.select_existing_iclicker_page=Mock(return_value=False)
        return browser

    def test_courses_page_skips_login_and_location_reset(self):
        browser=self.browser(page(COURSES,'Courses'))
        self.assertTrue(browser.start_login())
        browser.navigate.assert_not_called();browser.set_location.assert_not_called();browser.command.assert_not_called()

    def test_class_homepage_skips_login(self):
        browser=self.browser(page(FIXTURE_COURSES['CHEM 201'],'CHEM 201'))
        self.assertTrue(browser.start_login())
        browser.navigate.assert_not_called();browser.set_location.assert_not_called()

    def test_checked_in_class_is_not_navigated_or_refreshed(self):
        url=FIXTURE_COURSES['CHEM 201'].replace('/course/','/class/').removesuffix('/overview')
        browser=self.browser(page(url,'CHEM 201',checked=True))
        self.assertTrue(browser.start_login())
        browser.navigate.assert_not_called();browser.command.assert_not_called();browser.set_location.assert_not_called()

    def test_loading_course_gets_time_to_resolve_before_login(self):
        browser=self.browser(page(COURSES,''))
        browser.snapshot.side_effect=[page(COURSES,''),page(COURSES,'Courses')]
        with patch('app.browser.time.sleep'):
            self.assertTrue(browser.start_login())
        browser.navigate.assert_not_called()

    def test_checked_in_marker_alone_preserves_a_loading_class_header(self):
        browser=self.browser(page('https://student.iclicker.com/#/class/example','',checked=True))
        self.assertTrue(browser.start_login())
        browser.navigate.assert_not_called();browser.set_location.assert_not_called()

    def test_logged_out_user_still_gets_school_sign_in(self):
        browser=self.browser(page(LOGIN,login=True))
        browser.script=Mock(side_effect=[True,{ELEMENT:'go-button'}])
        with patch('app.browser.time.sleep'),patch.dict('os.environ',{'ICLICKER_SCHOOL':'Example University'}):
            self.assertFalse(browser.start_login())
        browser.navigate.assert_called_once_with(LOGIN)
        browser.set_location.assert_called_once_with(None)
        self.assertEqual(browser.script.call_args_list[0].args[1],'Example University')
        browser.command.assert_called_once_with('POST','/element/go-button/click',{})

    def test_unset_school_leaves_sign_in_manual(self):
        browser=self.browser(page(LOGIN,login=True))
        browser.script=Mock()
        with patch('app.browser.time.sleep'),patch.dict('os.environ',{'ICLICKER_SCHOOL':''}):
            self.assertFalse(browser.start_login())
        browser.navigate.assert_called_once_with(LOGIN)
        browser.script.assert_not_called()
        browser.command.assert_not_called()

    def test_login_controls_override_stale_course_route(self):
        snapshot=page(COURSES,'Courses',login=True)
        self.assertEqual(authentication_state(snapshot),'sign_in_required')
        browser=self.browser(snapshot);browser.script=Mock(return_value=False)
        with patch('app.browser.time.sleep'):
            browser.start_login()
        browser.navigate.assert_called_once_with(LOGIN)

    def restored(self,pages,original='blank'):
        browser=Chrome('unused');state={'handle':original}
        def command(method,path,data=None):
            if (method,path)==('GET','/window'):return state['handle']
            if (method,path)==('GET','/window/handles'):return list(pages)
            if (method,path)==('POST','/window'):state['handle']=data['handle']
        browser.command=command
        browser.snapshot=lambda *_:pages[state['handle']]
        browser.navigate=Mock()
        return browser,state

    def test_restored_checked_in_tab_takes_priority_over_courses_and_blank(self):
        pages={'blank':page('about:blank'),'courses':page(COURSES,'Courses'),
               'home':page(FIXTURE_COURSES['CHEM 201'],'CHEM 201'),
               'checked':page(FIXTURE_COURSES['CHEM 201'].replace('/course/','/class/').removesuffix('/overview'),'CHEM 201',True)}
        browser,state=self.restored(pages)
        self.assertTrue(browser.select_existing_iclicker_page())
        self.assertEqual(state['handle'],'checked');browser.navigate.assert_not_called()

    def test_restored_homepage_is_preserved(self):
        browser,state=self.restored({'blank':page('about:blank'),'home':page(FIXTURE_COURSES['BIO 101'],'BIO 101')})
        self.assertTrue(browser.select_existing_iclicker_page());self.assertEqual(state['handle'],'home')
        browser.navigate.assert_not_called()

    def test_loading_restored_class_tab_is_preserved_for_later_auth_check(self):
        browser,state=self.restored({'blank':page('about:blank'),'class':page('https://student.iclicker.com/#/class/example','')})
        self.assertTrue(browser.select_existing_iclicker_page());self.assertEqual(state['handle'],'class')
        browser.navigate.assert_not_called()

    def test_unrelated_site_is_not_treated_as_authenticated_iclicker(self):
        browser,state=self.restored({'blank':page('about:blank'),'other':page('https://example.com/#/courses','Courses')})
        self.assertFalse(browser.select_existing_iclicker_page());self.assertEqual(state['handle'],'blank')
        browser.navigate.assert_not_called()


if __name__=='__main__':unittest.main()
