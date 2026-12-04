"""First-run owner setup, available only inside the loopback Windows launcher."""
from hmac import compare_digest
from http.cookies import SimpleCookie
import secrets
import sqlite3
import threading
import time
from urllib.parse import parse_qs
from xml.sax.saxutils import escape


class LocalSetup:
    def __init__(self, application, create_owner, layout, stylesheet='/app.css'):
        self.application = application
        self.create_owner = create_owner
        self.layout = layout
        self.stylesheet = stylesheet
        self.key = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        self.expires = time.monotonic() + 1800
        self.finished = False
        self.lock = threading.Lock()

    def launch_path(self):
        return '/setup?key=' + self.key

    def __call__(self, env, start_response):
        if self.finished:
            return self.application(env, start_response)
        with self.lock:
            if self.finished:
                return self.application(env, start_response)
            return self._setup(env,start_response)

    def _setup(self, env, start_response):
        path = env.get('PATH_INFO','/')
        method = env['REQUEST_METHOD']
        expected = '127.0.0.1:' + env.get('SERVER_PORT','')
        def send(status, body='', headers=()):
            raw = body.encode()
            start_response(status,[('Content-Type','text/html; charset=utf-8'),('Content-Length',str(len(raw))),
                ('Cache-Control','no-store'),('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),
                ('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),*headers])
            return [raw]

        if env.get('REMOTE_ADDR')!='127.0.0.1' or env.get('HTTP_HOST')!=expected:
            return send('403 Forbidden','Owner setup is available on this computer only.')
        if method=='GET' and path in {self.stylesheet,'/app.js','/icon.png','/manifest.webmanifest'}:
            return self.application(env,start_response)
        if time.monotonic()>=self.expires:
            return send('410 Gone','Setup expired. Close Sai Mart and launch it again for a new setup link.')
        if path!='/setup' or method not in {'GET','POST'}:
            return send('404 Not Found',self.layout('First-time setup','<section><p>Open the setup link printed in the Sai Mart window on this computer.</p></section>'))
        if method=='GET' and env.get('QUERY_STRING',''):
            try:
                key = parse_qs(env['QUERY_STRING'],max_num_fields=4).get('key',[''])[0]
            except ValueError:
                key = ''
            if not compare_digest(key.encode(),self.key.encode()):
                return send('403 Forbidden','Open the private setup link from the Sai Mart window.')
            cookie = 'sai_owner_setup='+self.nonce+'; Path=/setup; Max-Age=1800; HttpOnly; SameSite=Strict'
            return send('303 See Other',headers=[('Set-Cookie',cookie),('Location','/setup')])

        cookies = SimpleCookie(env.get('HTTP_COOKIE',''))
        session = cookies.get('sai_owner_setup')
        if not session or not compare_digest(session.value.encode(),self.nonce.encode()):
            return send('403 Forbidden','Open the private setup link from the Sai Mart window.')
        error = ''
        if method=='POST':
            try:
                size = int(env.get('CONTENT_LENGTH') or '0')
                if not 0 < size <= 8192:
                    raise ValueError('Invalid setup form.')
                data = {k:v[-1] for k,v in parse_qs(env['wsgi.input'].read(size).decode(),
                        keep_blank_values=True,max_num_fields=9).items()}
                if not compare_digest(data.get('csrf','').encode(),self.nonce.encode()):
                    return send('403 Forbidden','Reload the setup page from the Sai Mart window.')
                self.create_owner(data.get('login',''),data.get('name',''),data.get('branch',''),
                                  data.get('password',''),data.get('repeat',''))
            except (ValueError,UnicodeError) as exc:
                error = str(exc)
            except (sqlite3.Error,OSError):
                error = 'Setup could not write the store database. Check that Sai Mart was extracted to a writable folder.'
            else:
                self.finished = True
                self.key = self.nonce = ''
                return send('303 See Other',headers=[('Set-Cookie','sai_owner_setup=; Path=/setup; Max-Age=0; HttpOnly; SameSite=Strict'),('Location','/?setup=done')])

        form = ('<section><h2>Create the first owner account</h2>'
                '<p>This is your real store. It starts empty, with no sample transactions.</p>'
                + (f'<p class="notice" role="alert">{escape(error)}</p>' if error else '')
                + '<form method="post" action="/setup" autocomplete="on">'
                + f'<input name="csrf" type="hidden" value="{self.nonce}">'
                + '<div class="fields">'
                '<label>Owner login ID <input name="login" required minlength="2" maxlength="40" autocomplete="username" spellcheck="false"></label>'
                '<label>Owner name <input name="name" maxlength="100" required></label>'
                '<label>First branch name <input name="branch" maxlength="120" required></label>'
                '<label>New password (at least 12 characters) <input name="password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required></label>'
                '<label>Retype password <input name="repeat" type="password" minlength="12" maxlength="128" autocomplete="new-password" required></label>'
                '</div><div class="shift-links"><button type="button" class="chip" data-toggle-password hidden>Show passwords</button><button>Create owner account</button></div></form></section>')
        return send('400 Bad Request' if error else '200 OK',self.layout('First-time store setup',form))
