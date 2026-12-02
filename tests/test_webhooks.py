import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone

from app.webhooks import Webhooks
from app.accounts import Accounts
from app.core import Store,Scheduler
from app.profiles import Profiles

GENERAL='https://discord.com/api/webhooks/100/general-token'
PROFILE='https://discord.com/api/webhooks/200/profile-token'
REQUESTS='https://discord.com/api/webhooks/300/requests-token'


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.calls=[];self.next_id=1000;self.fail_general=False
        self.hooks=Webhooks(Path(self.temp.name),GENERAL,REQUESTS,self.send,self.edit)

    def send(self,settings,message,url):
        if self.fail_general and url==GENERAL:raise OSError('private-provider-error')
        self.next_id+=1;ident=str(self.next_id)
        self.calls.append(('POST',url,message,ident));return ident

    def edit(self,settings,message,url,ident):
        self.calls.append(('PATCH',url,message,ident));return ident

    def test_profile_post_and_edit_are_mirrored_to_general(self):
        ident=self.hooks.send({},'Profile warning',PROFILE)
        self.hooks.flush()
        general_id=self.calls[-1][3]
        self.hooks.edit({},'Verified recovery',PROFILE,ident)
        self.hooks.flush()
        self.assertEqual([c[:2] for c in self.calls],[('POST',PROFILE),('POST',GENERAL),('PATCH',PROFILE),('PATCH',GENERAL)])
        self.assertEqual(self.calls[-1][3],general_id)
        self.assertEqual(self.calls[-1][2],'Verified recovery')

    def test_same_destination_is_not_duplicated_even_with_discord_alias(self):
        alias=GENERAL.replace('discord.com','discordapp.com')
        self.hooks.send({},'One message',alias);self.hooks.flush()
        self.assertEqual(len(self.calls),1)

    def test_request_channel_and_general_fallback(self):
        self.hooks.request('Recovery request');self.hooks.flush()
        self.assertEqual([c[1] for c in self.calls],[REQUESTS,GENERAL])
        self.calls.clear();self.hooks.configure({'clear_requests':True})
        self.hooks.request('Feedback fallback');self.hooks.flush()
        self.assertEqual([c[1] for c in self.calls],[GENERAL])
        self.assertTrue(self.hooks.state()['requests_use_general'])

    def test_failed_general_copy_retries_without_resending_profile_message(self):
        self.hooks.send({},'Warning',PROFILE);self.fail_general=True
        for _ in range(3):
            with self.hooks.db() as db:db.execute('UPDATE copies SET retry_at=0')
            self.hooks.flush()
        self.assertEqual(self.hooks.state()['failed_copies'],1)
        self.assertEqual(len([c for c in self.calls if c[1]==PROFILE]),1)
        self.fail_general=False;self.hooks.retry_copies();self.hooks.flush()
        self.assertEqual(self.hooks.state()['failed_copies'],0)
        self.assertEqual(len([c for c in self.calls if c[1]==PROFILE]),1)
        self.assertEqual(len([c for c in self.calls if c[1]==GENERAL]),1)
        self.assertNotIn(b'profile-token',self.hooks.db_path.read_bytes())

    def test_blank_settings_preserve_and_clear_is_explicit(self):
        self.hooks.configure({'general_url':'','requests_url':''})
        self.assertEqual(self.hooks.request_url(),REQUESTS)
        restored=Webhooks(Path(self.temp.name),sender=self.send,editor=self.edit)
        self.assertEqual(restored.request_url(),REQUESTS)
        self.assertNotIn('requests-token',json.dumps(restored.state()))
        restored.configure({'clear_general':True,'clear_requests':True})
        with self.assertRaises(ValueError):restored.request('No route')

    def test_edit_arriving_during_copy_updates_the_same_general_message(self):
        ident=self.hooks.send({},'Old status',PROFILE)
        original=self.hooks.sender
        def during(settings,message,url):
            if url==GENERAL:self.hooks.edit({},'New status',PROFILE,ident)
            return original(settings,message,url)
        self.hooks.sender=during;self.hooks.flush()
        self.hooks.sender=original;self.hooks.flush()
        self.assertEqual(len([c for c in self.calls if c[0]=='POST' and c[1]==GENERAL]),1)
        self.assertEqual(self.calls[-1][:3],('PATCH',GENERAL,'New status'))

    def test_missing_general_retains_a_copy_until_configured(self):
        self.hooks.configure({'clear_general':True})
        self.hooks.send({},'Keep this log',PROFILE)
        self.hooks.flush();self.assertEqual(self.hooks.state()['pending_copies'],1)
        self.hooks.configure({'general_url':GENERAL})
        self.hooks.flush();self.assertEqual(self.calls[-1][:3],('POST',GENERAL,'Keep this log'))

    def test_existing_general_is_preserved_and_scheduler_messages_are_routed(self):
        root=Path(self.temp.name)/'upgrade';root.mkdir()
        (root/'notifications.json').write_text(json.dumps({'url':PROFILE}),encoding='utf-8')
        accounts=Accounts(root/'accounts.json','owner-password-123')
        store=Store(root/'classcheck.sqlite3');store.save_settings({'notifications_enabled':True})
        scheduler=Scheduler(store,token=GENERAL)
        profiles=Profiles(root,accounts,store,scheduler,sender=self.send,editor=self.edit)
        now=datetime.now(timezone.utc)
        store.add_system_event('example','Routing test','Example alert',now,'auth_warning')
        scheduler.tick(now);profiles.hooks.flush()
        self.assertEqual([c[1] for c in self.calls],[PROFILE,GENERAL])
        self.assertTrue(self.calls[0][2].startswith('[admin]'))
        self.assertEqual(profiles.hooks.request_url(),GENERAL)
        profiles.stop()
