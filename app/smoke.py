"""Isolated Linux image check; never opens iClicker or the real user profile."""
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .browser import Chrome
from .core import Store


class LocalChrome(Chrome):
    def select_existing_iclicker_page(self):
        return True  # Keep about:blank; the production start() would open iClicker.


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body=b'<title>ClassCheck smoke</title><h1>Browser works</h1>'
        self.send_response(200);self.send_header('Content-Length',str(len(body)))
        self.end_headers();self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    with tempfile.TemporaryDirectory(prefix='classcheck-smoke-') as folder:
        root = Path(folder)
        store = Store(root / 'smoke.sqlite3')
        store.save_settings({'timezone':'America/New_York', 'paused':True})
        assert Store(root / 'smoke.sqlite3').settings()['paused']
        server=ThreadingHTTPServer(('127.0.0.1',0),FixtureHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        origin=f'http://127.0.0.1:{server.server_port}'
        try:
          for _ in range(2):
            chrome=LocalChrome(root/'browser')
            try:
                chrome.start()
                chrome.navigate(origin)
                assert chrome.script('return document.title') == 'ClassCheck smoke'
                chrome.set_location({'enabled':True,'latitude':40.5,'longitude':-74.25,'accuracy_m':20})
                chrome.command('POST','/goog/cdp/execute',{'cmd':'Browser.setPermission','params':{'permission':{'name':'geolocation'},'setting':'granted','origin':origin}})
                location=chrome.script('''return new Promise(resolve=>navigator.geolocation.getCurrentPosition(
                    p=>resolve([p.coords.latitude,p.coords.longitude,p.coords.accuracy]),
                    e=>resolve({error:e.code}),{timeout:5000,maximumAge:0}));''')
                assert location==[40.5,-74.25,20], 'Browser location did not match configured override'
                chrome.set_location(None)
                frame = chrome.screenshot()
                assert frame.startswith(b'\x89PNG'), 'No PNG browser preview'
            finally:
                chrome.close()
        finally:
            server.shutdown();server.server_close();thread.join(timeout=5)
    print('PASS: Chromium, ChromeDriver, location API override readback, preview PNG, profile reopen and SQLite persistence (isolated fixture).')


if __name__ == '__main__':
    main()
