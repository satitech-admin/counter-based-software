"""Open a verified snapshot copy alongside, never instead of, the live store."""
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime
import tempfile

import app


def run():
    try:
        print('RECOVERY COPY ONLY. The live shop and selected backup will remain unchanged.')
        raw = sys.argv[1] if len(sys.argv) == 2 else input('Enter the full path of the SQLite backup: ')
        source = Path(raw.strip().strip('"')).resolve()
        app.need(source.is_file(),'Backup file not found.')
        app.check_backup(source)
        root = app.DB.resolve().parent / 'recovery-copies'
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix=datetime.now(app.ZONE).strftime('%Y%m%d-'),dir=root))
        target = directory / 'recovered-shop.sqlite'
        app.restore_copy(source, target)
        print(f'Recovery copy: {target}',flush=True)
        print('Sign in using the owner credentials valid at the time of the backup.',flush=True)
        env = dict(os.environ, SAI_DB=str(target), SAI_BRAND='Sai Mart - RECOVERY COPY ONLY',
                   SAI_SECURE_COOKIE='0')
        return subprocess.call([sys.executable, '-X', 'utf8', str(app.ROOT/'app.py'), 'local-start',
                                '--port','8767'],env=env)
    except (OSError, ValueError, app.sqlite3.Error) as error:
        print(f'Recovery cannot continue: {error}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(run())
