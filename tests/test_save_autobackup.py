"""w-247: after a real play session the launch tracker starts a save backup
as its own detached job (`--backup-saves SLUG --auto`), so the session's end
is never held up; nothing for a crash at start, a game Nexus can't back up,
or with the switch off."""

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus.cli import sunshine  # noqa: E402

PREFIX = {'slug': 'g', 'wine_prefix': '/games/g/pfx'}
WINDOWS = {'slug': 'g', 'platform': 'windows', 'exe': 'C:\\G\\g.exe'}


class AfterSession(unittest.TestCase):
    def run_hook(self, entry, played=True, on=True):
        spawned = []
        with mock.patch.object(sunshine, 'load_config', lambda: {'auto_save_backup': on}), \
                mock.patch('nexus.platform.spawn_detached',
                           lambda cmd, **kw: spawned.append(cmd)):
            sunshine.backup_saves_after(entry['slug'], entry, played)
        return spawned

    def test_a_session_starts_one_detached_auto_backup(self):
        for entry in (PREFIX, WINDOWS):
            with self.subTest(entry=entry):
                cmd, = self.run_hook(entry)
                self.assertEqual(cmd[-3:], ['--backup-saves', 'g', '--auto'])

    def test_nothing_for_a_crash_a_store_game_or_with_the_switch_off(self):
        self.assertEqual(self.run_hook(PREFIX, played=False), [])
        self.assertEqual(self.run_hook(PREFIX, on=False), [])
        self.assertEqual(self.run_hook({'slug': 'g', 'source': 'gog'}), [])

    def test_a_failed_spawn_never_breaks_the_session_end(self):
        def boom(cmd, **kw):
            raise OSError("no")
        with mock.patch.object(sunshine, 'load_config', lambda: {'auto_save_backup': True}), \
                mock.patch('nexus.platform.spawn_detached', boom):
            sunshine.backup_saves_after('g', PREFIX, True)          # no exception


class Setting(unittest.TestCase):
    def test_on_unless_switched_off(self):
        from nexus.cli import config
        self.assertIs(config.load_config()['auto_save_backup'], True)


if __name__ == '__main__':
    unittest.main()
