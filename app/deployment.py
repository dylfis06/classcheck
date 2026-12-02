"""Deployment boundaries: fixed public origin and a single writer per data folder."""
import os
from pathlib import Path
from urllib.parse import urlsplit


def public_origin(value):
    if not value:
        return ''
    parsed = urlsplit(value)
    if (parsed.scheme not in ('https', 'http') or not parsed.hostname or
            parsed.username or parsed.password or parsed.path not in ('', '/') or
            parsed.query or parsed.fragment):
        raise ValueError('PUBLIC_URL must be an http(s) origin without a path or credentials.')
    # Validate the port, too; malformed values must fail before starting workers.
    parsed.port
    return f'{parsed.scheme}://{parsed.netloc}'.rstrip('/')


class DataLock:
    """Local OS lock; cannot coordinate independent Pi and Proxmox copies."""
    def __init__(self, root):
        self.path = Path(root) / '.classcheck.lock'
        self.file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open('a+b')
        try:
            if os.name == 'posix':
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                self.file.seek(0)
                self.file.write(b'0'); self.file.flush(); self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.file.close()
            raise RuntimeError('Another ClassCheck process is using this data directory.') from None
        return self

    def __exit__(self, *_):
        self.file.close()
