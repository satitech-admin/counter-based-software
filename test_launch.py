"""Exercise first-run, login, sale, reports, restart, and recovery through real HTTP."""
import contextlib
import http.cookiejar
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from app import ROOT, today


class LaunchTest(unittest.TestCase):
    @contextlib.contextmanager
    def server(self, command):
        with subprocess.Popen(
            [sys.executable, 'app.py', command, '--port', '0'],
            cwd=ROOT, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding='utf-8',
        ) as process:
            try:
                process.stdin.write('owner\nTest Owner\nMain Branch\n'+self.password+'\n'+self.password+'\n')
                process.stdin.flush()
                self.assertRegex(line := process.stdout.readline() if command=='serve' else self.wait_for_url(process), r'Open http://127\.0\.0\.1:\d+')
                self.base = line.split()[1].rstrip('/')
                yield
            finally:
                process.terminate()
                process.communicate(timeout=8)

    def wait_for_url(self, process):
        seen = []
        for line in process.stdout:
            seen.append(line)
            if 'Open http' in line:
                return line
        self.fail(''.join(seen))

    def cli(self, *args):
        return subprocess.run([sys.executable,'app.py',*args], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=15)

    def request(self, client, path, data=None, json_result=False):
        headers = {'X-SAI-Json':'1'} if json_result else {}
        req = Request(self.base + path, data=urlencode(data).encode() if data is not None else None, headers=headers)
        try:
            with client.open(req, timeout=5) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            self.fail(error.geturl() + ' ' + error.read().decode('utf-8', errors='replace'))

    def login(self, login):
        jar = http.cookiejar.CookieJar()
        client = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar))
        _, _, page = self.request(client, '/')
        self.assertIn(b'Sign in',page)
        token = next(c.value for c in jar if c.name=='sai_login')
        self.assertEqual(self.request(client,'/login',dict(login=login,password=self.password,csrf=token))[0],200)
        return client, next(c.value for c in jar if c.name=='sai_session')

    def post(self, client, token, path, **data):
        return self.request(client,'/'+path,dict(data,csrf=token),json_result=True)

    def test_local_workflow_and_backup(self):
        self.password = 'test-'+secrets.token_hex(10)
        with tempfile.TemporaryDirectory(prefix='sai-launch-') as tmp:
            db = Path(tmp)/'store.sqlite'
            self.env = dict(os.environ, SAI_DB=str(db), SAI_SECURE_COOKIE='0', BROWSER='nonexistent-test-browser', PYTHONIOENCODING='utf-8')
            with self.server('local-start'):
                owner, token = self.login('owner')
                self.assertEqual(self.request(owner, '/healthz')[2], b'Sai Mart ready')
                self.post(owner, token, 'counter', branch=1, name='QA Counter')
                self.post(owner, token, 'employee', branch=1, role='cashier', name='QA Cashier',
                          password=self.password, login='cashier', target=0)
                self.post(owner, token, 'shift', branch=1, counter=1, employee=2, label='Morning',
                          day=today(), mode='bills', opening='50')
                cashier, csrf = self.login('cashier')
                sale = dict(shift=1, bill='QA-001', request=secrets.token_hex(16), cash='60', upi='40')
                self.post(cashier, csrf, 'sale', **sale)
                self.post(cashier, csrf, 'sale', **sale)  # Retry must not duplicate the sale.
                for fmt, prefix in [('pdf', b'%PDF'), ('xlsx', b'PK')]:
                    _, headers, body = self.request(owner, '/history?format='+fmt)
                    self.assertTrue(body.startswith(prefix))
                    self.assertIn('attachment',headers['Content-Disposition'])
                self.assertEqual(self.cli('local-backup').returncode,0)
                originals = list((db.parent/'backups').glob('sai-mart-*.sqlite'))
                self.assertEqual(len(originals),1)
                snapshot = originals[0]
                self.assertEqual(self.cli('check-backup','--file',str(snapshot)).returncode,0)
                original = snapshot.read_bytes()
                self.assertNotEqual(self.cli('backup','--file',str(snapshot)).returncode,0)
                self.assertEqual(snapshot.read_bytes(),original)
                with contextlib.closing(sqlite3.connect(snapshot)) as backup:
                    self.assertEqual(backup.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
                    self.assertEqual(backup.execute('SELECT count(*) FROM sales').fetchone()[0],1)
                recovery = db.with_name('recovery.sqlite')
                invalid = db.with_name('invalid.sqlite')
                invalid.write_text('not a sqlite database')
                self.assertNotEqual(self.cli('restore-copy','--file',str(snapshot),'--target',str(db)).returncode,0)
                self.assertNotEqual(self.cli('restore-copy','--file',str(invalid),'--target',str(recovery)).returncode,0)
                self.assertFalse(recovery.exists())
                result = self.cli('restore-copy','--file',str(snapshot),'--target',str(recovery))
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertNotEqual(self.cli('restore-copy','--file',str(snapshot),'--target',str(recovery)).returncode,0)
                with contextlib.closing(sqlite3.connect(recovery)) as restored:
                    self.assertEqual(restored.execute('SELECT bill FROM sales').fetchone()[0], 'QA-001')
                    self.assertEqual(restored.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)
                with contextlib.closing(sqlite3.connect(db)) as live:
                    self.assertGreater(live.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)


            with self.server('serve'):
                owner, _ = self.login('owner')
                self.assertIn(b'QA-001',self.request(owner,'/history')[2])
                self.assertIn(b'QA Cashier',self.request(owner,'/history')[2])
                self.assertIn(b'QA Counter',self.request(owner,'/history')[2])

            self.env.update(SAI_DB=str(recovery),SAI_BRAND='Sai Mart - RECOVERY COPY ONLY')
            with self.server('serve'):
                owner, _ = self.login('owner')
                self.assertIn(b'RECOVERY COPY ONLY',self.request(owner,'/')[2])
                self.assertIn(b'QA-001',self.request(owner,'/history')[2])
                self.assertTrue(self.request(owner,'/receipt?sale=1')[2].startswith(b'%PDF'))

    def test_demo_keeps_real_store_separate(self):
        with tempfile.TemporaryDirectory(prefix='sai-real-store-') as tmp:
            original = Path(tmp)/'real.sqlite'
            unchanged = b'no demo access to this sentinel'
            original.write_bytes(unchanged)
            self.env = dict(os.environ, SAI_DB=str(original), PYTHONIOENCODING='utf-8')
            with subprocess.Popen([sys.executable,'demo_start.py','--port','0','--no-browser'],
                    cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8') as demo:
                try:
                    lines = [demo.stdout.readline() for _ in range(3)]
                    self.assertIn('DEMO ONLY',lines[0])
                    self.assertIn('No password',lines[1])
                    self.base = lines[2].split()[1].rstrip('/')
                    jar = http.cookiejar.CookieJar()
                    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar))
                    page = self.request(client,'/')[2]
                    self.assertIn(b'Open Owner Demo',page)
                    self.assertIn(b'Open Cashier Demo',page)
                    self.assertNotIn(b'type="password"',page)
                    csrf = next(c.value for c in jar if c.name=='sai_demo_login')
                    self.assertEqual(self.request(client,'/demo-login',dict(demo_role='owner',csrf=csrf))[0],200)
                    self.assertTrue(any(c.name=='sai_demo_session' for c in jar))
                    self.assertFalse(any(c.name=='sai_session' for c in jar))
                    self.assertIn(b'DEMO-1001',self.request(client,'/history')[2])
                    self.assertIn(b'DEMO ONLY',self.request(client,'/')[2])
                    jar2 = http.cookiejar.CookieJar()
                    cashier = build_opener(ProxyHandler({}),HTTPCookieProcessor(jar2))
                    self.request(cashier,'/')
                    token = next(c.value for c in jar2 if c.name=='sai_demo_login')
                    self.assertEqual(self.request(cashier,'/demo-login',dict(demo_role='cashier',csrf=token))[0],200)
                    self.assertIn(b'Demo Cashier',self.request(cashier,'/entry')[2])
                finally:
                    demo.terminate()
                    demo.communicate(timeout=8)
            self.assertEqual(original.read_bytes(),unchanged)
