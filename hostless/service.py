"""Private bot jobs and a public, read-only host health endpoint."""
import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
MOSCOW = ZoneInfo('Europe/Moscow')

def publish_window(now):
    return now.weekday() == 2 and (930 <= now.hour * 100 + now.minute < 1400)

def initialize(path):
    if not path.parent.is_dir():
        raise RuntimeError('Persistent /data volume required')
    with path.with_suffix('.init.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            return
        seed = (ROOT / 'history_seed.sqlite3').as_uri() + '?mode=ro'
        temporary = path.with_suffix('.staging')
        with sqlite3.connect(seed, uri=True) as source, sqlite3.connect(temporary) as target:
            source.backup(target)
            assert target.execute('PRAGMA quick_check').fetchone() == ('ok',)
        temporary.replace(path)

def run_job(db_path, job, args, timeout):
    with db_path.with_suffix('.' + job + '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        p = subprocess.Popen([sys.executable, *args], cwd=ROOT, start_new_session=True)
        try:
            return p.wait(timeout=timeout) == 0
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            print(job + ' timed out; check the delivery record before retrying.', flush=True)
            return False

def run_loop(db_path, job):
    last_run = None
    while True:
        now = datetime.now(MOSCOW)
        tick = (now.date(), now.hour, now.minute // 15)
        if job == 'commands':
            run_job(db_path, job, ['adventures_bot.py', '--commands'], 60)
        elif publish_window(now) and tick != last_run:
            last_run = tick
            run_job(db_path, job, ['adventures_bot.py', '--once'], 2400)
        threading.Event().wait(45 if job == 'commands' else 5)

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ('/', '/health'):
            self.send_error(404)
            return
        body = json.dumps({'service': 'adventures-bot',
                           'active': os.getenv('BOT_ACTIVE') == '1'}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass

def main():
    os.umask(0o077)
    db_path = Path(os.environ.setdefault('BOT_DB_PATH','/data/adventures_bot.sqlite3'))
    initialize(db_path)
    active = os.getenv('BOT_ACTIVE') == '1'
    if active or os.getenv('BOT_VALIDATE') == '1':
        if not run_job(db_path, 'check', ['check.py'], 90):
            raise SystemExit('Startup rejected by the read-only Telegram check')
    if active:
        for job in ('commands', 'publish'):
            threading.Thread(target=run_loop,args=(db_path, job),daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8080'))),Health).serve_forever()

if __name__ == '__main__':
    main()
