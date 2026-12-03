"""Deployment boundaries: fixed public origin and a single writer per data folder."""
import ipaddress
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

LOG = logging.getLogger('classcheck.deployment')
_ignored_reporters = set()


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


def trusted_proxies(value):
    """Proxies (IPs or CIDR ranges) allowed to report the visitor's address in CF-Connecting-IP."""
    try:
        return tuple(ipaddress.ip_network(item.strip(), strict=False) for item in value.split(',') if item.strip())
    except ValueError:
        raise ValueError('TRUSTED_PROXIES must be comma-separated IP addresses or CIDR ranges.') from None


def client_key(peer, forwarded, proxies):
    """Rate-limit key: the visitor behind a trusted proxy, otherwise the connecting socket."""
    address = ipaddress.ip_address(peer)
    if forwarded:
        if any(address in network for network in proxies):
            try:
                address = ipaddress.ip_address(forwarded.strip())
            except ValueError:
                pass
        elif peer not in _ignored_reporters:
            _ignored_reporters.add(peer)
            LOG.warning('Ignoring CF-Connecting-IP from %s. If that is your tunnel or reverse proxy, '
                        'add it to TRUSTED_PROXIES so sign-in limits apply per visitor.', peer)
    # One IPv6 visitor normally controls a whole /64; per-address limits would be trivial to rotate.
    if address.version == 6:
        return str(ipaddress.ip_network(f'{address}/64', strict=False))
    return str(address)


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
