"""Prepare the persistent database and start the production WSGI process."""

import os
from contextlib import closing
from pathlib import Path


DATA_MOUNT = Path('/var/data')


def prepare_database():
    os.umask(0o077)
    mount = DATA_MOUNT.resolve()
    configured_db = os.environ.get('SAI_DB')
    if not configured_db or Path(configured_db).resolve().parent != mount:
        raise RuntimeError('Set SAI_DB to a database file directly under /var/data.')
    if not os.path.ismount(mount):
        raise RuntimeError('The database disk must be mounted at /var/data before startup.')
    if os.environ.get('SAI_SECURE_COOKIE') != '1':
        raise RuntimeError('Enable secure cookies for HTTPS with SAI_SECURE_COOKIE=1.')

    import app
    with closing(app.connection(Path(configured_db).resolve())) as db, db:
        if not app.one(db, "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"):
            db.executescript((app.ROOT/'schema.sql').read_text())
        app.finance.migrate(db)
        app.purchasing.migrate(db)


if __name__ == '__main__':
    port = int(os.environ['PORT'])
    prepare_database()
    os.execvp('gunicorn', [
        'gunicorn', '--bind', f'0.0.0.0:{port}', '--workers', '1',
        '--worker-class', 'gthread', '--threads', '4', 'app:app',
    ])
