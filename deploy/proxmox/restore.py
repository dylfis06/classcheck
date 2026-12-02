"""Read a trusted private cold-backup tar from stdin into an EMPTY /data volume.

Run in a one-off Docker container, as root, with no network. Reject traversal,
devices and escaping links; discard only stale Chromium host lock files.
"""
import os
from pathlib import Path, PurePosixPath
import sys
import tarfile

def safe_member(member, destination):
    if PurePosixPath(member.name).name in ('SingletonLock','SingletonCookie','SingletonSocket','DevToolsActivePort','.classcheck.lock'):
        return None
    return tarfile.data_filter(member, destination)


def restore(root, stream):
    if any(root.iterdir()):
        raise ValueError('Refusing to overwrite nonempty /data. Use a new volume.')
    with tarfile.open(fileobj=stream, mode='r|gz') as archive:
        archive.extractall(root, filter=safe_member)
    for folder, dirs, files in os.walk(root, followlinks=False):
        for entry in [Path(folder), *(Path(folder) / name for name in dirs + files)]:
            os.chown(entry, 10001, 10001, follow_symlinks=False)
            if not entry.is_symlink():
                os.chmod(entry, 0o700 if entry.is_dir() else 0o600)
    print('Restored private data; ownership 10001:10001. Keep staging mode enabled.')


if __name__ == '__main__':
    restore(Path('/data'), sys.stdin.buffer)
