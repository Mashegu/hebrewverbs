"""Install account-owned Personal Lists on the two test services."""
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen
import hashlib
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time

from patch_account_list import registration, storage

HERE = Path(__file__).resolve().parent
SITE = 'https://hebrewverbs-api.duckdns.org/verbs-ai-test.html'
OLD_PAGE = '279800b63b6a77df52e548dd397e332d347ea4440228f7e82bf0795bd55cecdf'
STAMP = datetime.now().strftime('%Y%m%d-%H%M%S-%f')


def read(url, timeout=5):
    with urlopen(url, timeout=timeout) as response:
        return response.read()


def listeners(port):
    return subprocess.check_output(['ss', '-H', '-ltnp', 'sport', '=', f':{port}'], text=True)


class Service:
    def __init__(self, port, module, health):
        self.port = port
        self.health = health
        pids = set(re.findall(r'pid=(\d+)', listeners(port)))
        if len(pids) != 1:
            raise ValueError(f'Expected one listener on {port}')
        self.pid = int(pids.pop())
        proc = Path(f'/proc/{self.pid}')
        self.cwd = proc.joinpath('cwd').resolve(strict=True)
        self.argv = [os.fsdecode(x) for x in proc.joinpath('cmdline').read_bytes().split(b'\0') if x]
        if module not in self.argv or proc.stat().st_uid != os.geteuid():
            raise ValueError(f'Unexpected process on {port}')
        self.env = dict(x.split(b'=', 1) for x in proc.joinpath('environ').read_bytes().split(b'\0') if b'=' in x)

    def restart(self):
        if listeners(self.port).strip():
            os.kill(self.pid, signal.SIGTERM)
            deadline = time.monotonic() + 20
            while listeners(self.port).strip():
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'Port {self.port} remained occupied')
                time.sleep(.2)
        with tempfile.NamedTemporaryFile(prefix=f'hebrewverbs-{self.port}-', suffix='.log', delete=False) as log:
            child = subprocess.Popen(self.argv, cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.pid = child.pid
        deadline = time.monotonic() + 15
        while child.poll() is None and time.monotonic() < deadline:
            try:
                read(f'http://127.0.0.1:{self.port}{self.health}', timeout=1)
                return
            except OSError:
                time.sleep(.2)
        raise RuntimeError(f'Service {self.port} failed to start. Log: {log.name}')


def write_atomic(path, content, metadata=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(content)
    staged = Path(f.name)
    try:
        if metadata:
            shutil.copystat(metadata, staged)
            info = metadata.stat()
            os.chown(staged, info.st_uid, info.st_gid)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def main():
    account = Service(8003, 'registration:app', '/registration-test/account/session')
    verbs = Service(8001, 'academy_minimal_candidate:app', '/health')
    read(f'http://127.0.0.1:{account.port}{account.health}')
    read(f'http://127.0.0.1:{verbs.port}{verbs.health}')

    # Read the application’s resolved database path using its own configuration.
    db_result = subprocess.run(
        [account.argv[0], '-c', 'import registration; print(registration.accounts.DB_PATH.resolve())'],
        cwd=account.cwd, env=account.env, check=True, capture_output=True, text=True, timeout=10,
    )
    db = Path(db_result.stdout.splitlines()[-1]).resolve(strict=True)
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=3) as conn:
        conn.execute('SELECT s.account_id FROM account_sessions s JOIN accounts a ON a.id=s.account_id '
                     'WHERE s.token_hash=? AND s.expires>? LIMIT 0', ('', 0))

    live = read(SITE + '?v=before-' + STAMP)
    new_page = (HERE / 'verbs-ai-test.html').read_bytes()
    if live == new_page:
        print('Page already updated. No changes made.')
        return
    if hashlib.sha256(live).hexdigest() != OLD_PAGE:
        raise ValueError('Published page has changed. No files changed.')
    pages = {p.resolve() for root in ('/var/www', '/srv', '/usr/share/nginx', '/opt', '/root', '/home')
             for p in Path(root).rglob('verbs-ai-test.html') if p.is_file() and p.read_bytes() == live}
    if len(pages) != 1:
        raise ValueError(f'Expected one published page, found {len(pages)}')
    page = pages.pop()

    reg_path = account.cwd / 'academy_test_storage.py'
    storage_path = verbs.cwd / 'academy_test_storage.py'
    bridge = verbs.cwd / 'account_list_bridge.py'
    config = verbs.cwd / 'account_list_database.txt'
    if any(path.exists() for path in (bridge, config)):
        raise ValueError('A bridge is already configured. No files changed.')
    reg_new = registration(reg_path.read_text(encoding='utf-8'))
    storage_new = storage(storage_path.read_text(encoding='utf-8'))
    bridge_bytes = (HERE / bridge.name).read_bytes()
    for code, path in ((reg_new, reg_path), (storage_new, storage_path), (bridge_bytes, bridge)):
        compile(code, str(path), 'exec')
    changes = [(reg_path, reg_new.encode()), (storage_path, storage_new.encode()),
               (bridge, bridge_bytes), (config, (str(db) + '\n').encode()), (page, new_page)]
    backups = {}
    for path, _ in changes:
        if path.exists():
            backup = path.with_name(path.name + '.bak-' + STAMP)
            shutil.copy2(path, backup)
            backups[path] = backup
    modified, restarted = [], []
    try:
        for path, data in changes[:-1]:
            write_atomic(path, data, backups.get(path, storage_path))
            modified.append(path)
        for service in (account, verbs):
            restarted.append(service)
            service.restart()
        write_atomic(page, new_page, backups[page])
        modified.append(page)
        if read(SITE + '?v=after-' + STAMP) != new_page:
            raise RuntimeError('Updated page is not served')
    except BaseException:
        for path in reversed(modified):
            if path in backups:
                backup = backups[path]
                write_atomic(path, backup.read_bytes(), backup)
            else:
                path.unlink(missing_ok=True)
        for service in restarted:
            service.restart()
        raise
    print('Installed on ports 8003 and 8001. Backups:', STAMP)
    print('Sign out and sign back in once to activate the account list.')


if __name__ == '__main__':
    main()
