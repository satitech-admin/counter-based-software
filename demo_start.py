"""Start an isolated, disposable Sai Mart training demo; never open a real database."""
import argparse
from contextlib import closing
import os
import secrets
from pathlib import Path
import tempfile
import webbrowser
from wsgiref.simple_server import make_server


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='sai-mart-demo-') as directory:
        path = Path(directory) / 'DEMO-ONLY.sqlite'
        os.environ.update(SAI_DB=str(path), SAI_BRAND='Sai Mart - DEMO ONLY', SAI_SECURE_COOKIE='0')
        import app
        password = 'Demo-'+secrets.token_urlsafe(12)
        password_hash = app.password_hash(password)
        with closing(app.connection()) as db, db:
            db.executescript((app.ROOT/'schema.sql').read_text())
            app.finance.migrate(db)
            app.purchasing.migrate(db)
            db.execute("INSERT INTO branches(id,name) VALUES (1,'Training Branch')")
            db.execute("INSERT INTO counters(id,branch,name) VALUES (1,1,'Counter A')")
            db.executemany("""INSERT INTO users(id,login,name,password,role,branch)
                           VALUES (?,?,?,?,?,?)""", [
                (1,'demo-owner','Demo Owner',password_hash,'owner',None),
                (2,'demo-cashier','Demo Cashier',password_hash,'cashier',1)])
            db.execute("""INSERT INTO shifts(id,counter,employee,day,label,mode,opening)
                         VALUES (1,1,2,?,'Training shift','bills',50000)""",(app.today(),))
            db.execute("""INSERT INTO products(id,branch,sku,name,cost,price,minimum)
                         VALUES (1,1,'DEMO-TEA','Demo Tea',3500,6000,4)""")
            app.purchasing.move(db, 1, 20, 'Training opening stock', app.today())
            user = app.one(db,'SELECT * FROM users WHERE id=2')
            app.sale_entry(db,user,dict(shift=1,bill='DEMO-1001',cash='60',items='DEMO-TEA,1',
                                        request=secrets.token_hex(16)))
        def sample_app(environ, start_response):
            # Only this launcher attaches the internal marker, and it always uses disposable sample data.
            environ['sai.local_sample_app'] = True
            return app.app(environ,start_response)

        with make_server('127.0.0.1',args.port,sample_app,server_class=app.ThreadedServer) as server:
            url = f'http://127.0.0.1:{server.server_port}/'
            print('DEMO ONLY. Do not enter real shop records. This demo uses a separate database.')
            print('In the browser, click Open Owner Demo or Open Cashier Demo. No password is needed.')
            print(f'Open {url}',flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__=='__main__':
    run()
