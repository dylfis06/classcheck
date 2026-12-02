"""Offline checks for restored private data; does not start any workers."""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from .deployment import DataLock


def check(root, reset_locks=False):
    with DataLock(root):
        databases = list(root.rglob('*.sqlite3'))
        if not databases:
            raise RuntimeError('No SQLite databases found; verify the restored volume.')
        for path in databases:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise RuntimeError('SQLite integrity check failed. Keep the source backup.')
        profiles = [root / 'browser-profile', *root.glob('users/*/browser-profile')]
        if reset_locks:
            for profile in profiles:
                for name in ('SingletonLock', 'SingletonSocket', 'SingletonCookie', 'DevToolsActivePort'):
                    path = profile / name
                    if path.is_symlink() or path.is_file():
                        path.unlink()
        print(f'PASS: {len(databases)} SQLite files checked. Browser locks reset: {reset_locks}. No credentials displayed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reset-browser-locks', action='store_true')
    options = parser.parse_args()
    check(Path(os.environ.get('DATA_DIR','/data')), options.reset_browser_locks)
