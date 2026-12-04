"""Production startup checks using an isolated SQLite database."""

import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import app
import render_start


class RenderStartupTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(patch.stopall)
        self.mount = Path(directory.name).resolve()
        self.path = self.mount/'sai-mart.sqlite'
        patch('render_start.DATA_MOUNT',self.mount).start()
        patch.dict(os.environ, {
            'SAI_DB': str(self.path),
            'SAI_SECURE_COOKIE': '1',
        }).start()

    def test_missing_disk_stops_startup(self):
        with patch('render_start.os.path.ismount', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'disk must be mounted'):
                render_start.prepare_database()

    def test_insecure_cookie_configuration_stops_startup(self):
        with patch('render_start.os.path.ismount', return_value=True):
            with patch.dict(os.environ, {'SAI_SECURE_COOKIE': '0'}):
                with self.assertRaisesRegex(RuntimeError, 'Enable secure cookies'):
                    render_start.prepare_database()

    def test_startup_preserves_existing_rows_and_adds_migrations(self):
        with closing(app.connection(self.path)) as db, db:
            db.executescript((app.ROOT / 'schema.sql').read_text())
            db.execute("INSERT INTO branches(name) VALUES ('Existing branch')")
        with patch('render_start.os.path.ismount', return_value=True):
            render_start.prepare_database()
            render_start.prepare_database()
        with closing(app.connection(self.path)) as db:
            self.assertEqual(db.execute('SELECT name FROM branches').fetchone()[0], 'Existing branch')
            for table in ('stock_batches', 'credit_receipts'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
