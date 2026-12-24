"""w-299: config.toml has one reading. The CLI's and the window's loaders are
fed the same files and must agree, and no hand-edited file may crash any
reader."""

import contextlib
import io
import re
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import (alerts, configfile, gamedb, notify, paths, session, slowplay,  # noqa: E402
    torrent, updates)
from nexus.cli import config as cli_config, setupfacts  # noqa: E402
from nexus.gui import config as gui_config  # noqa: E402
from nexus.sources import epic_content  # noqa: E402

SECTIONS = ('steamgriddb', 'integrations', 'install', 'snapshots', 'runner', 'heroic', 'discord',
            'repacks', 'report', 'stats', 'steam', 'friends', 'itad', 'deals', 'history', 'saves',
            'epic', 'gog', 'news', 'gamedb', 'torrent', 'downloads', 'alerts', 'notify',
            'session', 'updates')
SWITCHES = {'steam': ('integrations', 'steam'), 'desktop': ('integrations', 'desktop'),
            'heroic': ('integrations', 'heroic'), 'keep_awake': ('integrations', 'keep_awake'),
            'unattended': ('install', 'unattended'), 'trash_repack': ('install', 'trash_repack'),
            'subvolumes': ('install', 'subvolumes'), 'repacks': ('repacks', 'enabled'),
            'report_relay': ('report', 'relay'),
            'import_steam_log': ('history', 'import_steam_log'), 'ledger': ('history', 'ledger'),
            'auto_save_backup': ('saves', 'auto_backup'), 'prefer_native': ('gog', 'prefer_native'),
            'send_playtime_epic': ('epic', 'send_playtime'),
            'send_playtime_gog': ('gog', 'send_playtime')}
OPT_IN = {'trash_repack', 'send_playtime_epic', 'send_playtime_gog'}

# Every reader of the file besides the two load_config
EVERYWHERE = (alerts.settings, notify.settings, session.settings, torrent.settings,
              gamedb.settings, slowplay.option, updates.enabled, updates.token,
              setupfacts._repacks_was, epic_content._prefer)


class Readers(unittest.TestCase):
    def setUp(self):
        self.addCleanup(paths.CONFIG_PATH.unlink, missing_ok=True)
        paths.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    def both(self, text: str) -> tuple[dict, dict]:
        paths.CONFIG_PATH.write_text(text, encoding='utf-8')
        with contextlib.redirect_stderr(io.StringIO()):
            c = cli_config.load_config()
        g = gui_config.load_config()
        shared = {k: v for k, v in c.items() if not k.startswith('epic_')}   # the CLI's own
        self.assertEqual({k: g[k] for k in shared}, shared)
        return c, g

    def test_each_switch_reads_the_same_however_it_is_written(self):
        for key, (sec, name) in SWITCHES.items():
            for written, want in (('true', True), ('"true"', True), ('1', True), ('"yes"', True),
                                  ('false', False), ('"false"', False), ('0', False),
                                  ('"no"', False), ('[]', key not in OPT_IN)):
                with self.subTest(key=key, written=written):
                    self.assertIs(self.both(f'[{sec}]\n{name} = {written}\n')[0][key], want)

    def test_defaults(self):
        c, g = self.both('')
        for key in SWITCHES:
            self.assertIs(c[key], key not in OPT_IN, key)
        self.assertEqual((c['runner'], c['install_unpack'], c['snapshots_keep'], c['scan_dirs']),
                         ('auto', 'run', 1, []))
        self.assertIsNone(c['stats_count'])
        self.assertIsNone(g['error'])

    def test_friends_needs_a_real_true(self):
        for written, want in (('true', True), ('"true"', False), ('1', False), ('false', False)):
            self.assertIs(self.both(f'[friends]\nenabled = {written}\n')[0]['friends_enabled'],
                          want)

    def test_the_install_count_needs_a_real_answer(self):
        for written, want in (('true', True), ('false', False), ('"true"', None), ('1', None)):
            self.assertIs(self.both(f'[stats]\ncount = {written}\n')[0]['stats_count'], want)

    def test_a_section_that_is_a_plain_value_counts_as_not_set(self):
        plain, _ = self.both('')
        paths.CONFIG_PATH.write_text('')
        want = [f() for f in EVERYWHERE]
        for sec in SECTIONS:
            for value in ('"x"', '[1]', '3'):
                with self.subTest(section=sec, value=value):
                    self.assertEqual(self.both(f'{sec} = {value}\n')[0], plain)
                    self.assertEqual([f() for f in EVERYWHERE], want)

    def test_values_of_the_wrong_type(self):
        c, _ = self.both('[install]\nbase = true\nscan_dirs = "~/one"\n[snapshots]\nkeep = inf\n'
                         '[runner]\nbackend = 5\n[integrations]\nsteam_mode = 5\n'
                         'steam_account = 123\n[friends]\nsteamid = 765\n')
        self.assertIsNone(c['install_base'])
        self.assertEqual((c['scan_dirs'], c['snapshots_keep'], c['steam_account'],
                          c['friends_steamid']), (['~/one'], 1, '123', '765'))

    def test_a_broken_file_is_the_defaults_and_the_window_says_so(self):
        plain, _ = self.both('')
        c, g = self.both('[install\n')
        self.assertEqual(c, plain)
        self.assertIn(str(paths.CONFIG_PATH), g['error'])

    def test_a_key_in_the_environment_wins(self):
        paths.CONFIG_PATH.write_text('[itad]\nkey = "file"\n')
        with mock.patch.dict('os.environ', {'ITAD_API_KEY': ' env '}):
            self.assertEqual(configfile.load()['itad_key'], 'env')
        self.assertEqual(configfile.load()['itad_key'], 'file')

    def test_a_quoted_off_switch_is_off_for_the_shared_modules(self):
        paths.CONFIG_PATH.write_text('[gamedb]\nenabled = "false"\nupload_library = "false"\n'
                                     '[updates]\ncheck = "false"\n[alerts]\natl = "false"\n')
        with mock.patch.dict('os.environ', {'NEXUS_GAMEDB_TOKEN': ''}):
            s = gamedb.settings()
        self.assertEqual((s['enabled'], s['upload_library'], updates.enabled(),
                          alerts.settings()['atl']), (False,) * 4)


class Example(unittest.TestCase):
    """config.example.toml lists every key the app reads, and no other."""
    # Read, but not for the example: old keys, and overrides for when Epic
    # changes its launcher (vault: Config Keys).
    UNLISTED = {('integrations', 'steam_mode'), ('heroic', 'proton'), ('epic', 'client_id'),
                ('epic', 'client_secret'), ('epic', 'user_agent'), ('epic', 'label'),
                ('epic', 'cdn')}
    TEXT = (REPO / 'config.example.toml').read_text(encoding='utf-8')

    def setUp(self):
        self.addCleanup(paths.CONFIG_PATH.unlink, missing_ok=True)
        paths.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    def test_as_shipped_it_changes_nothing(self):
        paths.CONFIG_PATH.unlink(missing_ok=True)
        plain = cli_config.load_config(), gui_config.load_config()
        paths.CONFIG_PATH.write_text(self.TEXT, encoding='utf-8')
        self.assertEqual((cli_config.load_config(), gui_config.load_config()), plain)

    def test_it_lists_every_key_that_is_read(self):
        lines = []
        for ln in self.TEXT.splitlines():
            m = re.match(r'(?:# )?([a-z_]+) = ', ln)
            # the Windows block shows base and scan_dir a second time
            if ln.startswith('[') or (m and "= '" not in ln):
                lines.append(ln.removeprefix('# '))
        data, read = tomllib.loads('\n'.join(lines)), set()

        class Section(dict):
            name = ''

            def get(self, key, default=None):
                read.add((self.name, key))
                return super().get(key, default)

            def __getitem__(self, key):
                read.add((self.name, key))
                return super().__getitem__(key)

            def __contains__(self, key):
                read.add((self.name, key))
                return super().__contains__(key)

        class File(dict):
            def get(self, name, default=None):
                s = Section(super().get(name, {}))
                s.name = name
                return s

        with mock.patch.object(configfile, 'read', lambda path=None: File(data)), \
                contextlib.redirect_stderr(io.StringIO()):
            cli_config.load_config()
            for reader in (gui_config.load_config, *EVERYWHERE):
                reader()
        listed = {(sec, key) for sec, keys in data.items() for key in keys}
        self.assertEqual(sorted(read - self.UNLISTED - listed), [], "read, not in the example")
        self.assertEqual(sorted(listed - read), [], "in the example, read by nothing")


if __name__ == '__main__':
    unittest.main()
