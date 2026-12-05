"""The Windows UI, checked on Linux: with FEATURES set to what Windows has
(nothing Linux-only), no Proton, Heroic, Wine, perf or Sunshine control
shows; save backup (shared, through the Ludusavi manifest there) does.
Offscreen, every CLI call stubbed."""

import unittest
from unittest import mock

try:
    from test_gui_layout import nx, check_no_leaked_windows
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, check_no_leaked_windows
from tests.patching import set_gui  # noqa: E402

from nexus import features, platform  # noqa: E402

if nx is not None:
    from nexus.gui import (dashboard, details, install, library, setup, storage, system, topbar,
        win_actions)
    from nexus.gui.theme import G
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QLabel

WINDOWS = features.WINDOWS

LINUX_ACTIONS = ('add-heroic', 'remove-heroic', 'follow-base', 'protongen',
                 'benchmark', 'pause-toggle', 'add-sunshine', 'remove-sunshine',
                 'check-integrity', 'snapshots', 'set-proton')


def windows():
    return mock.patch.object(features, 'FEATURES', WINDOWS)


def linux():
    return mock.patch.object(features, 'FEATURES', features.ALL)


class Calls(list):
    """A signal's calls, as argument tuples (a bound method, not a lambda slot)."""

    def add(self, *args):
        self.append(args)


GAME = {'slug': 'a', 'display_name': 'A', 'source': 'nexus', 'launcher': '/a',
        'playing': True, 'sunshine': False, 'heroic': False, 'owned_dir': True}
STEAM = {'slug': 's', 'display_name': 'S', 'source': 'steam', 'launcher': '/s', 'appid': 1}


@unittest.skipIf(nx is None, "PyQt6 not available")
class Actions(unittest.TestCase):
    def keys(self, g):
        return {a.key for a in nx.game_actions(g)}

    def test_windows_offers_nothing_linux_only(self):
        with windows():
            keys = self.keys(GAME) | self.keys(STEAM)
        self.assertFalse(keys & set(LINUX_ACTIONS), keys & set(LINUX_ACTIONS))
        self.assertFalse([k for k in keys if k.startswith('tool:')])
        self.assertIn('uninstall', keys)
        self.assertIn('add-steam', keys)
        self.assertIn('restore-saves', keys)

    def test_save_backup_can_still_be_turned_off(self):
        with mock.patch.object(features, 'FEATURES', WINDOWS - {'save_backup'}):
            self.assertNotIn('restore-saves', self.keys(GAME))

    def test_linux_keeps_them(self):
        with linux():
            keys = self.keys(GAME) | self.keys(STEAM)
        self.assertLessEqual({'add-heroic', 'protongen', 'restore-saves', 'pause-toggle',
                              'add-sunshine', 'tool:winecfg', 'check-integrity',
                              'snapshots'}, keys)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Details(unittest.TestCase):
    def setUp(self):
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)

    def tearDown(self):
        set_gui('cli_json', self._cli_json)

    def panel(self):
        p = details.DetailsPanel()
        p.resize(380, 900)
        p.show()
        self.addCleanup(p.deleteLater)
        return p

    def test_windows_hides_linux_only_parts(self):
        with windows():
            p = self.panel()
            p.show_games([dict(GAME, playing=False)])
            for w in (p.sec_launch, p.snap_box, p.btn_heroic, p.ov_heroic, p.pg_notice):
                self.assertTrue(w.isHidden(), w)
            p._fill_tips({'protondb': {'tier': 'gold', 'total': 3}})
            self.assertNotIn("linux", p.tiles.keys())          # ProtonDB / Deck: Linux only
            self.assertFalse(p.tiles.tile["linux"].isVisibleTo(p))
            self.assertFalse(p.sec_files.isHidden())       # rename, exe, Steam: Windows too
            self.assertFalse(p.sec_trouble.isHidden())
            self.assertFalse(p.confirm_backup.isHidden())
            p.show_games([GAME, STEAM])
            for key in details.BATCH_NEEDS:
                self.assertFalse(p.batch_btns[key].isVisibleTo(p), key)
            sent = []
            p.request.connect(lambda args, *_: sent.append(args))
            p.show_games([dict(GAME, playing=False)])
            p.confirm_backup.setChecked(True)
            p._do_uninstall()
        self.assertIn('--save-backup', sent[0])

    def test_linux_shows_them(self):
        with linux():
            p = self.panel()
            p.show_games([dict(GAME, playing=False)])
            for w in (p.sec_launch, p.btn_heroic, p.confirm_backup):
                self.assertFalse(w.isHidden(), w)
            p._fill_tips({'protondb': {'tier': 'gold', 'total': 3}})
            self.assertIn("linux", p.tiles.keys())
            sent = []
            p.request.connect(lambda args, *_: sent.append(args))
            p._do_uninstall()
            self.assertIn('--save-backup', sent[0])
            self.assertNotIn('--remove-snapshots', sent[0])      # kept unless ticked
            p.confirm_snaps.show()
            p.confirm_snaps.setChecked(True)
            p._do_uninstall()
        self.assertIn('--remove-snapshots', sent[1])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Pages(unittest.TestCase):
    def test_no_proton_icon_on_windows(self):
        bar = topbar.TopBar()
        self.addCleanup(bar.deleteLater)
        with windows():
            proton = bar.add_icon(G['proton'], "Proton")
            gear = bar.add_icon(G['settings'], "Settings")
        self.assertTrue(proton.isHidden())
        self.assertFalse(gear.isHidden())

    def test_settings_rows(self):
        with windows():
            page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        for c in (page.heroic, page.runner, page.proton, page.al_proton):
            self.assertFalse(page.row_of[c].available, c)
        for c in (page.steam, page.base, page.scan_dir, page.scan_more, page.tor_client,
                  page.gdb_token, page.key, page.al_atl, page.ctl_double, page.desktop,
                  page.agent, page.tray):
            self.assertTrue(page.row_of[c].available, c)
        # The app-menu switch is the Start Menu one; the agent's is Start with Windows.
        self.assertEqual(page.row_of[page.desktop].title.text(), "Start Menu shortcuts")
        self.assertEqual(page.row_of[page.agent].title.text(), "Start with Windows")
        self.assertTrue(page.row_of[page.agent].matches("startup"))
        self.assertEqual(list(page.categories), ['look', 'events', 'library', 'playing',
                                                 'installing', 'alerts', 'accounts', 'system'])
        self.assertTrue(page.categories['playing'].adv.isHidden())   # Runner only
        self.assertTrue(page.groups['playing.windows'].isHidden())

    def test_settings_rows_on_linux_are_unchanged(self):
        with linux():
            page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        for c in (page.heroic, page.desktop, page.runner, page.proton, page.al_proton,
                  page.agent):
            self.assertTrue(page.row_of[c].available, c)
        self.assertEqual(page.row_of[page.desktop].title.text(),
                         "Add new games to the app menu")
        self.assertEqual(page.row_of[page.agent].title.text(),
                         "Keep working while Nexus is closed")
        with linux():
            page.set_agent_status({'systemd': False})
        self.assertFalse(page.agent.isEnabled())
        self.assertIn("systemd", page.agent_row.desc.text())

    def test_start_with_windows_switch(self):
        with windows():
            page = nx.SettingsPage()
            self.addCleanup(page.deleteLater)
            asked = Calls()
            page.background_changed.connect(asked.add)
            # What --agent-status says on Windows: no systemd, a Startup shortcut.
            page.set_agent_status({'startup': True, 'systemd': False, 'enabled': False})
            self.assertTrue(page.agent.isEnabled())             # never "needs systemd"
            self.assertFalse(page.agent.isChecked())
            self.assertIn("sign in", page.agent_row.desc.text())
            page.agent.setChecked(True)
            self.assertEqual(asked, [('agent', True)])
            page.set_agent_status({'startup': True, 'systemd': False, 'enabled': True})
            self.assertTrue(page.agent.isChecked())
            self.assertTrue(page.agent_row.desc.text().startswith("On"))
            page.agent.setChecked(False)
            self.assertEqual(asked[-1], ('agent', False))
            page.set_controls({'close_to_tray': False})
            self.assertNotIn("niri", page.tray_row.desc.text())

    def test_health_fix_buttons_only_open_windows_pages(self):
        from PyQt6.QtWidgets import QPushButton
        from nexus import platform
        from nexus.cli import doctor
        h = system.HealthPage()
        self.addCleanup(h.deleteLater)
        h.btn_ok_toggle.setChecked(True)
        h.checks = [
            {'group': 'Requirements', 'status': 'warn', 'title': 'Free space', 'detail': '9 GB',
             'fix': '', 'actions': [{'label': 'Storage settings', 'steam': False,
                                     'args': ['--open-url', 'ms-settings:storagesense']}]},
            {'group': 'Requirements', 'status': 'warn', 'title': 'Long paths', 'detail': 'off',
             'fix': '', 'actions': [{'label': 'How to turn it on', 'steam': False,
                                     'args': ['--open-url', doctor.LONG_PATHS_HELP]}]},
            {'group': 'Integrations', 'status': 'info', 'title': 'Windows Defender',
             'detail': 'on', 'fix': '',
             'actions': [{'label': 'Windows Security', 'steam': False,
                          'args': ['--open-url', 'windowsdefender://threatsettings']},
                         {'label': 'Elsewhere', 'steam': False,
                          'args': ['--open-url', 'https://example.com/']}]}]
        jobs, opened = Calls(), []
        h.request.connect(jobs.add)
        with windows():
            h._render()
        buttons = {b.text(): b for b in h.findChildren(QPushButton)}
        self.assertNotIn("Elsewhere", buttons)                  # not a page a fix may open
        with mock.patch.object(platform, 'open_url', side_effect=lambda u: opened.append(u)
                               or True):
            for name in ("Storage settings", "How to turn it on", "Windows Security"):
                buttons[name].click()
        self.assertEqual(opened, ['ms-settings:storagesense', doctor.LONG_PATHS_HELP,
                                  'windowsdefender://threatsettings'])
        self.assertEqual(jobs, [])                              # opened here, never a job
        toasts = Calls()
        h.toast.connect(toasts.add)
        with mock.patch.object(platform, 'open_url', return_value=False):
            buttons["Storage settings"].click()
        self.assertEqual(toasts[0][1], 'error')

    def test_health_linux_fixes_still_run_as_jobs(self):
        from PyQt6.QtWidgets import QPushButton
        h = system.HealthPage()
        self.addCleanup(h.deleteLater)
        h.checks = [{'group': 'Games', 'status': 'fail', 'title': 'G: missing', 'detail': '',
                     'fix': '', 'actions': [{'label': 'Prune missing games', 'steam': True,
                                             'args': ['--prune', '--yes']}]}]
        jobs = Calls()
        h.request.connect(jobs.add)
        with linux():
            h._render()
        next(b for b in h.findChildren(QPushButton)
             if b.text() == "Prune missing games").click()
        self.assertEqual(jobs[0][0], ['--prune', '--yes'])

    def test_health_rows(self):
        checks = [{'group': 'Performance', 'title': 'scx'},
                  {'group': 'Integrations', 'title': 'Heroic'},
                  {'group': 'Integrations', 'title': 'Steam account'}]
        with windows():
            left = [c['title'] for c in checks if system.check_supported(c)]
        self.assertEqual(left, ['Steam account'])
        with linux():
            self.assertTrue(all(system.check_supported(c) for c in checks))

    def test_storage_categories(self):
        page = storage.StoragePage()
        self.addCleanup(page.deleteLater)
        cands = [{'id': c, 'category': c, 'size': 1, 'path': '/x', 'title': c}
                 for c in ('mesa-cache', 'shadercache', 'orphan-prefix', 'old-logs')]
        with windows(), mock.patch.object(page, '_fill_quarantine', lambda *_: None):
            try:
                page._fill_cleanup({'candidates': cands}, None)
            except (KeyError, TypeError):
                pass                    # rendering details don't matter here
        self.assertEqual([c['category'] for c in page.cands], ['old-logs'])

    def test_dashboard_has_no_proton_tile(self):
        with windows():
            st = dashboard.system_status([], [], [], {'families': {'ge': {'update': True,
                                                                          'latest': 'GE-10'}}})
        self.assertNotIn('proton', [t['key'] for t in st['tiles']])
        self.assertIsNone(st['attention'])

    def test_proton_page_asks_nothing_on_windows(self):
        """The window refreshes it at start-up; on Windows that put "Couldn't
        read Proton builds: --protons isn't available" on screen."""
        from nexus.gui import protonpage
        page = protonpage.ProtonPage()
        self.addCleanup(page.deleteLater)
        with windows(), mock.patch.object(protonpage, 'cli_json') as cj:
            page.refresh()
        cj.assert_not_called()
        with linux(), mock.patch.object(protonpage, 'cli_json') as cj:
            page.refresh()
        self.assertTrue(cj.called)

    def test_list_view_hides_proton_column(self):
        with windows():
            lv = library.ListView()
        self.addCleanup(lv.deleteLater)
        self.assertTrue(lv.isColumnHidden(lv.COLS.index("Proton")))

@unittest.skipIf(nx is None, "PyQt6 not available")
class InstallPages(unittest.TestCase):
    """The Install page and first-run setup: no Proton, runner or protongen
    on Windows, and the install folder's warnings (Program Files, OneDrive)."""
    CONFIG = {'steam': True, 'heroic': True, 'desktop': True, 'unattended': True}
    WARN = ["it's in Program Files, where older games can't write their saves"]

    def setUp(self):
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)

    def tearDown(self):
        set_gui('cli_json', self._cli_json)

    def install_page(self):
        page = nx.InstallPage()
        self.addCleanup(page.deleteLater)
        return page

    def test_install_page_on_windows(self):
        with windows(), mock.patch.object(install, 'protongen_has_default', return_value=True), \
                mock.patch.object(platform, 'install_base_warnings', return_value=self.WARN):
            page = self.install_page()
            page.open(dict(self.CONFIG, install_base=r'C:\Program Files\Games'))
            cmd = page._command(r'D:\Downloads\Game', '')
        for w in (page.use_base, page.use_base_row, page.deps, page.deps_row, page.heroic):
            self.assertTrue(w.isHidden(), w)
        self.assertEqual(page.desktop.text(), "Start Menu")
        self.assertEqual(page.desktop.accessibleName(), "Start Menu shortcut")
        self.assertNotIn('--use-base-profile', cmd)
        self.assertNotIn('--deps', cmd)
        self.assertFalse(page.base_note.isHidden())
        self.assertIn(r"C:\Program Files\Games: it's in Program Files", page.base_note.text())
        self.assertEqual(page.add_cards['folder'].note.text(), "Added where it is")

    def test_install_page_on_linux(self):
        with linux(), mock.patch.object(install, 'protongen_has_default', return_value=True), \
                mock.patch.object(platform, 'install_base_warnings', return_value=[]):
            page = self.install_page()
            page.open(self.CONFIG)
            cmd = page._command('/r/Game', '')
        for w in (page.use_base, page.use_base_row, page.deps, page.deps_row, page.heroic):
            self.assertFalse(w.isHidden(), w)
        self.assertEqual(page.desktop.text(), "App menu")
        self.assertEqual(page.desktop.accessibleName(), "Add to the app menu")
        self.assertIn('--use-base-profile', cmd)
        self.assertTrue(page.base_note.isHidden())
        self.assertEqual(page.add_cards['folder'].note.text(), "Copied into its own prefix")

    def opened(self, config=None, pg=False):
        with mock.patch.object(install, 'protongen_has_default', return_value=pg), \
                mock.patch.object(platform, 'install_base_warnings', return_value=[]):
            page = self.install_page()
            page.open(config or self.CONFIG)
        return page

    def test_golden_argv_linux(self):
        """The install command line, option by option (what the panel's
        chips and switches must keep producing)."""
        with linux():
            page = self.opened()
            page.show()                              # checks that read isVisible()
            base = ['--yes', '--log', '--defer-steam']
            self.assertEqual(nx.cli_args(page._command('/r/G', '')), ['/r/G'] + base)
            for w in (page.steam, page.heroic, page.desktop, page.artwork):
                w.setChecked(not w.isChecked())
            page.silent.setChecked(False)
            for w in (page.verify, page.import_save, page.skipmem, page.skipdisk,
                      page.use_base):
                w.setChecked(True)
            page.deps.setText('vcrun2019')
            self.assertEqual(
                nx.cli_args(page._command('/r/G', 'My Game')),
                ['/r/G'] + base + ['--name', 'My Game', '--interactive', '--deps', 'vcrun2019',
                 '--verify', '--skip-mem-check', '--skip-disk-check', '--import-save',
                 '--use-base-profile', '--no-steam', '--no-heroic', '--no-desktop',
                 '--no-artwork'])
            self.assertEqual(
                nx.cli_args(page._command('/g/Folder', '', imported=True)),
                ['--import', '/g/Folder'] + base + ['--interactive', '--deps', 'vcrun2019',
                 '--use-base-profile', '--no-steam', '--no-heroic', '--no-desktop',
                 '--no-artwork'])
            page.pick_exe('/w/drive_c/X/X.exe')
            page.in_prefix.setVisible(True)
            page.in_prefix.setChecked(True)
            page.silent.setChecked(True)
            sent = Calls()
            page.submit.connect(lambda cmd, name, slug: sent.add(cmd))
            page._go()
            self.assertEqual(
                nx.cli_args(sent[0][0]),
                ['--add-exe', '/w/drive_c/X/X.exe'] + base + ['--in-prefix', '--deps', 'vcrun2019',
                 '--use-base-profile', '--no-steam', '--no-heroic', '--no-desktop',
                 '--no-artwork'])

    def test_golden_argv_linux_ignore_safety(self):
        with linux():
            page = self.opened()
            page.show()
            page._pick('/r/G', 'G')
            page._safety_done('/r/G', {'verdict': 'danger', 'findings': []})
            page.safety_ok.setChecked(True)
            sent = Calls()
            page.submit.connect(lambda cmd, name, slug: sent.add(cmd))
            page._go()
        self.assertEqual(nx.cli_args(sent[0][0]),
                         ['/r/G', '--yes', '--log', '--defer-steam', '--ignore-safety'])

    def test_golden_argv_windows(self):
        with windows():
            page = self.opened()
            base = ['--yes', '--log', '--defer-steam', '--no-heroic']
            self.assertEqual(nx.cli_args(page._command(r'D:\G', '')), [r'D:\G'] + base)
            self.assertEqual(nx.cli_args(page._command(r'D:\G', '', imported=True)),
                             ['--import', r'D:\G'] + base)

    def test_install_base_default_comes_from_the_platform(self):
        self.assertEqual(nx.INSTALL_BASE_DEFAULT,
                         str(platform.default_install_base(nx.HOME)))
        with windows():
            page = setup.SetupPage()
            self.addCleanup(page.deleteLater)
            page.open({}, {})
            page.set_facts(None, 'timed out')        # one default card, free space unknown
        self.assertEqual(page.folder_label.text(), nx.INSTALL_BASE_DEFAULT)
        self.assertEqual(page.drives.count(), 1)

    def test_setup_on_windows(self):
        """No Heroic tile or switch, the Start Menu, the Windows agent text, a
        folder warning on the Where games go step."""
        drives = [{'id': 'c', 'path': 'C:\\', 'fs': 'NTFS', 'free': 9e10, 'total': 5e11,
                   'folder': r'C:\Program Files\Games', 'default': True, 'steam_games': 3,
                   'warnings': self.WARN}]
        with windows(), mock.patch.object(platform, 'install_base_warnings',
                                          side_effect=lambda b: self.WARN
                                          if 'Program Files' in str(b) else []):
            page = setup.SetupPage()
            self.addCleanup(page.deleteLater)
            page.open({}, {})
            page.set_found({'steam': 3, 'heroic': 5, 'heroic_stores': ['Epic']})
            page.set_facts({'default_base': r'C:\Program Files\Games', 'drives': drives,
                            'torrent': None, 'needs': [], 'repacks_was': True}, '')
            self.assertEqual([k for k, _ in page.steps], ['play', 'where', 'look', 'services'])
            self.assertEqual(sorted(page.integrations), ['desktop', 'steam'])
            names = [t.findChildren(QLabel)[0].text()
                     for t in page.found.findChildren(setup.SourceTile)]
            self.assertEqual(names, ["Steam"])
            page.show_step(1)
            self.assertIn("of 3", page.step_note.text())
            self.assertFalse(page.folder_warn.isHidden())
            self.assertIn("Program Files", page.folder_warn.text())
            rows = page._rows(page.need_rows)
            self.assertEqual(rows[0].need['title'], "Long paths and free space are fine")
            texts = [w.text() for w in page.findChildren(QLabel)]
            self.assertIn("Starts with Windows and sits in the tray.", texts)
            self.assertFalse(any('Heroic' in t or 'systemd' in t for t in texts), texts)
            updates, _ = page.answers_now()
        self.assertNotIn(('runner', 'proton'), updates)
        self.assertNotIn(('install', 'base'), updates)          # the default: nothing to write

    def test_setup_on_linux_has_heroic(self):
        with linux():
            page = setup.SetupPage()
        self.addCleanup(page.deleteLater)
        self.assertEqual(sorted(page.integrations), ['desktop', 'heroic', 'steam'])

    def test_setup_shows_a_few_themes_and_keeps_yours(self):
        """Setup shows a short list of themes (Settings has them all); setting
        up again with one only Settings lists keeps it, not the first card."""
        with linux():
            page = setup.SetupPage()
        self.addCleanup(page.deleteLater)
        self.assertEqual(page.theme.count(), len(nx.SETUP_THEMES))
        self.assertTrue(set(nx.SETUP_THEMES) <= set(nx.THEMES))
        self.assertIn('contrast', nx.SETUP_THEMES)
        with mock.patch.object(setup, 'cli_json'):
            page.open({}, {'theme': 'ocean', 'scale': 1.0})
        self.assertEqual(page._look()['theme'], 'ocean')
        with mock.patch.object(setup, 'cli_json'):
            page.open({}, {'theme': 'ocean', 'scale': 1.0})     # no second card
        self.assertEqual(page.theme.count(), len(nx.SETUP_THEMES) + 1)

    def test_setup_cards_answer_like_the_menus(self):
        """Theme and size are cards, the switches sit on cards: the same
        answers come out, and a click on a card is a click on its choice."""
        with windows():
            page = setup.SetupPage()
            self.addCleanup(page.deleteLater)
            page.open({}, {'theme': 'dawn', 'scale': 1.25})
            self.assertEqual(page._look(), {'theme': 'dawn', 'scale': 1.25})
            looks = []
            page.preview.connect(looks.append)
            page.theme.group.button(page.theme.findData('moon')).click()
            page.size.group.button(page.size.findData(1.5)).click()
            self.assertEqual(looks[-1], {'theme': 'moon', 'scale': 1.5})
            card = page.agent.parentWidget()
            self.assertIsInstance(card, setup.ToggleCard)
            QTest.mouseClick(card, Qt.MouseButton.LeftButton)
            self.assertTrue(page.agent.isChecked())
            self.assertEqual(card.property('on'), 'true')
            QTest.mouseClick(page.integrations['steam'].parentWidget(),
                             Qt.MouseButton.LeftButton)
            u, opts = page.answers_now()
            self.assertIs(u[('integrations', 'steam')], False)       # flipped: written
            self.assertNotIn(('integrations', 'desktop'), u)           # as it was: not
            self.assertEqual(opts, {'appearance': {'theme': 'moon', 'scale': 1.5},
                                    'agent': True})
            page.fork.group.button(page.fork.findData(False)).click()
            page.show_step(2)                      # play, look, services: look is #2
            self.assertEqual(page.key(), 'services')
            self.assertEqual((page.track.current, len(page.track.names),
                              page.track.optional_from), (2, 3, 2))
            self.assertEqual(page.step_note.text(), "Optional · Connect services")
            # The stack is as tall as the step shown, not the tallest step.
            self.assertEqual(page.stack.minimumSizeHint(),
                             page.stack.currentWidget().minimumSizeHint())

    def test_antivirus_text(self):
        title, text = win_actions.antivirus_text({'detections': [
            {'file': r'C:\Games\ffxv\vcruntime140_1_app.dll', 'threat': 'Trojan:Win32/Wacatac.H!ml',
             'at': '2026-10-23T12:00:00'}]})
        self.assertEqual(title, "Windows Defender removed a game file")
        self.assertTrue(text.startswith("vcruntime140_1_app.dll — Trojan:Win32/Wacatac.H!ml\nin C:"))
        self.assertIn("isn't in your library", text)
        self.assertIn("doesn't change antivirus settings", text)
        title, text = win_actions.antivirus_text({'detections': [], 'log_lines': [
            'ISDone.dll: An error occurred when unpacking!']})
        self.assertEqual(title, "An antivirus stopped the install")
        self.assertIn("ISDone.dll: An error occurred", text)


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(nx is None, "PyQt6 not available")
class SteamChip(unittest.TestCase):
    def chip(self, feats, root, current='all', games=()):
        """The Steam chip after _store_chips on a bare stand-in for the window."""
        from PyQt6.QtWidgets import QPushButton
        from nexus.gui.win_library import LibraryMixin

        class Stub:
            _store_chips = LibraryMixin._store_chips

        stub = Stub()
        stub.chips = {'steam': QPushButton(), 'epic': QPushButton()}
        stub._chip, stub._games = current, list(games)
        self.addCleanup(stub.chips['steam'].deleteLater)
        self.addCleanup(stub.chips['epic'].deleteLater)
        with mock.patch.object(features, 'FEATURES', feats), \
                mock.patch('nexus.paths.STEAM_ROOT', root):
            stub._store_chips()
        return stub.chips['steam']

    def test_windows_hides_steam_chip_without_steam(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(self.chip(WINDOWS, Path(d) / 'nope').isHidden())
            # In use, or the library has a Steam game: stays reachable.
            self.assertFalse(self.chip(WINDOWS, Path(d) / 'nope', current='steam').isHidden())
            self.assertFalse(self.chip(WINDOWS, Path(d) / 'nope',
                                       games=[{'source': 'steam'}]).isHidden())
            self.assertFalse(self.chip(WINDOWS, Path(d)).isHidden())     # Steam is there

    def test_linux_always_shows_steam_chip(self):
        from pathlib import Path
        self.assertFalse(self.chip(features.ALL, Path('/nonexistent-steam')).isHidden())


@unittest.skipIf(nx is None, "PyQt6 not available")
class StartupAndSettings(unittest.TestCase):
    def test_desktop_entry_only_where_the_feature_is(self):
        from nexus.gui import app
        with windows(), mock.patch.object(app, 'install_desktop_entry') as wrote:
            self.assertFalse(app.refresh_desktop_entry('/icon.png', ['--install-desktop']))
        wrote.assert_not_called()
        with linux(), mock.patch.object(app, 'install_desktop_entry') as wrote, \
                mock.patch.object(app, 'DESKTOP_PATH') as path, \
                mock.patch.object(app, 'LEGACY_DESKTOP') as legacy:
            path.exists.return_value = False
            legacy.exists.return_value = False
            self.assertTrue(app.refresh_desktop_entry('/icon.png', []))
        wrote.assert_called_once_with('/icon.png')

    def test_dedupe_text_follows_the_dup_order(self):
        with windows():
            page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        self.assertEqual(page.ctl_dedupe.itemText(0),
                         "Show it once (Nexus, then Steam, then GOG, then Epic)")
        with linux():
            page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        self.assertEqual(page.ctl_dedupe.itemText(0),
                         "Show it once (Nexus, then Steam, then GOG, then Heroic, then Epic)")

    def test_install_folder_warning_follows_the_field(self):
        warn = mock.patch.object(platform, 'install_base_warnings',
                                 side_effect=lambda b: ["it's in Program Files"]
                                 if 'Program Files' in str(b) else [])
        with windows(), warn:
            page = nx.SettingsPage()
            self.addCleanup(page.deleteLater)
            row = page.row_of[page.base]
            self.assertTrue(row.note.isHidden())
            page.base.setText(r'C:\Program Files\Games')
            self.assertFalse(row.note.isHidden())
            self.assertIn("it's in Program Files", row.note.text())
            page.base.setText(r'D:\Games')
            self.assertTrue(row.note.isHidden())


@unittest.skipIf(nx is None, "PyQt6 not available")
class SettingsCategories(unittest.TestCase):
    """w-76: Overview, seven categories with Advanced at the foot, a key on
    every row, and every control still reaching config.toml or a signal."""
    # A value each text field accepts, by the page's (or the Appearance
    # card's) attribute name: a new field fails the walk until it's here.
    VALID = {'base': '/tmp/nexus-games', 'scan_dir': '/tmp/nexus-dl',
             'scan_more': '/tmp/a; /tmp/b', 'account': 'someone', 'key': 'abc123',
             'gdb_url': 'https://gamedb.example.com', 'gdb_token': 'gdb_' + 'a' * 43,
             'gdb_device': 'Test PC', 'tor_url': 'http://127.0.0.1:9091', 'tor_user': 'me',
             'tor_pass': 'secret', 'tor_dir': '/tmp/nexus-torrents', 'tor_ratio': '1.5',
             'custom': '#123456', 'fr_key': '0123456789ABCDEF' * 2,
             'fr_steamid': '76561190000000001'}
    # Rows whose field is a one-off input, never saved (GOG's sign-in code).
    ONE_OFF_ROWS = {'accounts.gog_code'}
    # Rows whose only control is a button (they run something, not save).
    ACTION_ROWS = {'events.festive', 'library.fill_art', 'installing.torrent_test', 'alerts.test',
                   'system.backup', 'system.setup', 'system.version', 'system.update',
                   'system.check_updates', 'system.go_back', 'system.whats_new',
                   'system.config_file',
                   'accounts.friends_whose', 'accounts.friends_status',
                   'accounts.friends_gamedb',
                   'accounts.friends_privacy', 'accounts.gog_account', 'accounts.gog_open',
                   'accounts.gog_sign_out',
                   'system.stats_preview', 'system.stats_sent',
                   'playing.base_profile'}

    def page(self):
        page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        return page

    def test_every_row_has_one_unique_key(self):
        page = self.page()
        rows = [r for cat in page.categories.values() for r in cat.rows]
        self.assertEqual(len(rows), len(set(map(id, rows))))
        from nexus import features
        # w-150: "Read Steam's game log" is a Linux-only row (steam_log feature);
        # w-151: "Estimate play from play-time totals" is on both editions;
        # w-168: "Go back to <version>" is on both, shown on Linux only
        # w-177: Snowfall (Appearance)
        # w-217: Motion (Appearance)
        # w-186: Base launch profile (Playing; shown on Linux only)
        # w-191: "A new free game on your services" (Alerts)
        # w-201: GOG account, Sign in, Code from GOG, Sign out (Accounts)
        # w-226: Offer new events, Restore my own look, the Festive card (Special events)
        self.assertEqual(len(page.rows), 91 + features.has('steam_log') + features.has('proton')
                         + features.has('native_games'))
        self.assertEqual(sorted(page.rows.values(), key=id), sorted(rows, key=id))
        for key, row in page.rows.items():
            cat, _, short = key.partition('.')
            self.assertIn(cat, page.categories)
            self.assertTrue(short, key)
            self.assertEqual(row.key, key)
        self.assertIs(page.rows['playing.runner'], page.row_of[page.runner])
        self.assertIn(page.rows['playing.runner'], page.categories['playing'].adv_body.rows)

    def _walk(self):
        from PyQt6.QtWidgets import QLineEdit
        from nexus.gui.config import load_config
        from nexus.gui.widgets import NoWheelCombo, SegmentedControl
        from nexus.gui.settings import Swatch, Switch
        from tests.patching import patch_gui
        base = load_config()
        saved, signals = [], []
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', lambda: dict(base)), \
                patch_gui('cli_json', lambda *a, **k: None):
            page = self.page()
            page.controls_changed.connect(lambda d: signals.append(('controls', d)))
            page.appearance.changed.connect(lambda d: signals.append(('look', d)))
            page.background_changed.connect(lambda k, on: signals.append((k, on)))
            page.events_option.connect(lambda k, on: signals.append((k, on)))
            page.load()
            page.set_agent_status({'enabled': False, 'systemd': True})
            names = {id(v): k for obj in (page, page.appearance) for k, v in vars(obj).items()
                     if isinstance(v, QLineEdit)}
            walked = 0
            for key, row in page.rows.items():
                if row.switch is page.show_owned or key in self.ONE_OFF_ROWS:
                    continue                    # the window wires it (library.json)
                before = (len(saved), len(signals))
                sw = row.findChildren(Switch)
                combos = row.findChildren(NoWheelCombo)
                fields = row.findChildren(QLineEdit)
                segs = row.findChildren(SegmentedControl)
                swatches = [s for s in row.findChildren(Swatch) if not s.isChecked()]
                if sw:
                    sw[0].setEnabled(True)
                    sw[0].toggle()
                elif combos:
                    box = combos[0]
                    box.setEnabled(True)
                    if box.count() < 2:
                        box.addItem("GE-Proton-test", "GE-Proton-test")
                    i = (box.currentIndex() + 1) % box.count()
                    box.setCurrentIndex(i)
                    box.activated.emit(i)
                elif segs:
                    seg = segs[0]
                    other = next(k for k in seg.keys() if k != seg.current())
                    seg.set_current(other, animate=False, emit=True)
                elif fields and id(fields[0]) in names:
                    edit = fields[0]
                    self.assertIn(names[id(edit)], self.VALID, f"{key}: add a valid value")
                    edit.setEnabled(True)
                    edit.setText(self.VALID[names[id(edit)]])
                    edit.editingFinished.emit()
                elif swatches:
                    swatches[0].click()
                else:
                    self.assertIn(key, self.ACTION_ROWS, f"{key} has no control")
                    continue
                self.assertNotIn(key, self.ACTION_ROWS)
                walked += 1
                self.assertTrue(len(saved) > before[0] or len(signals) > before[1],
                                f"{key}: its control reaches neither save_config nor a signal")
                if len(saved) > before[0] and before[0]:
                    self.assertNotEqual(saved[-1], saved[before[0] - 1], key)
        self.assertEqual(walked, len(page.rows) - len(self.ACTION_ROWS)
                         - len(self.ONE_OFF_ROWS) - 1)
        return page

    def test_slow_while_playing_saves_to_downloads(self):
        from tests.patching import patch_gui
        from nexus.gui.config import load_config
        base = load_config()
        self.assertIs(base['slow_while_playing'], False)            # off by default
        base.update(torrent_client=None, repacks=True)
        saved = []
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', lambda: dict(base)), \
                patch_gui('cli_json', lambda *a, **k: None):
            page = self.page()
            page.load()
            self.assertIs(page.tor_slow.isChecked(), False)
            self.assertFalse(page.row_of[page.tor_slow].available)     # no client chosen
            page.tor_client.setCurrentIndex(page.tor_client.findData('transmission'))
            page.tor_client.activated.emit(page.tor_client.currentIndex())
            self.assertTrue(page.row_of[page.tor_slow].available)
            saved.clear()
            page.tor_slow.setChecked(True)                          # saves as it changes
            self.assertEqual(saved[-1].get(('downloads', 'slow_while_playing')), True)
            self.assertIn("limits you set in", page.row_of[page.tor_slow].desc.text())

    def test_every_control_reaches_save_or_a_signal(self):
        with linux():
            self._walk()

    def test_wiring_walk_on_windows(self):
        with windows():                         # hidden rows still save
            page = self._walk()
            self.assertFalse(page.row_of[page.runner].available)

    def test_windows_hides_linux_groups_and_empty_advanced(self):
        with windows():
            page = self.page()
            page.load()
            self.assertIn("Theatre:", page._state_lines()['playing'])
        self.assertTrue(page.groups['playing.windows'].isHidden())
        self.assertTrue(page.categories['playing'].adv.isHidden())
        self.assertFalse(page.categories['installing'].adv.isHidden())
        with linux():
            page = self.page()
            page.load()
        self.assertFalse(page.groups['playing.windows'].isHidden())
        self.assertFalse(page.categories['playing'].adv.isHidden())

    def test_opens_on_overview_and_old_keys_alias(self):
        page = self.page()
        self.assertEqual(page.current_category(), 'overview')
        self.assertFalse(page.overview.isHidden())
        self.assertTrue(all(c.isHidden() for c in page.categories.values()))
        for old, (cat, row) in {'gamedb': ('accounts', 'deals'),
                                'controls': ('playing', None),
                                'artwork': ('accounts', 'sgdb_key'),
                                'background': ('alerts', 'agent'),
                                'about': ('system', 'version'),
                                'library': ('library', None)}.items():
            page.open_at(old)
            self.assertEqual(page.current_category(), cat, old)
            self.assertEqual([k for k, c in page.categories.items() if not c.isHidden()], [cat])
            self.assertTrue(page.overview.isHidden())
            self.assertTrue(page.nav_btns[cat].isChecked())
        page.open_at('installing', 'scan_more')         # a row under Advanced opens it
        self.assertTrue(page.categories['installing'].adv.is_open)
        page.open_at('no such place')                   # ignored
        self.assertEqual(page.current_category(), 'installing')
        page.open_at('installing', 'no_such_row')       # the category still opens
        self.assertEqual(page.current_category(), 'installing')
        page.open_at()
        self.assertFalse(page.overview.isHidden())

    @mock.patch.object(features, 'FEATURES', features.ALL)     # the Proton alert counts
    def test_overview_state_lines_and_worth_a_look(self):
        from nexus.gui.config import load_config
        from tests.patching import patch_gui
        cfg = {**load_config(), 'repacks': False, 'api_key': None}
        with patch_gui('load_config', lambda: dict(cfg)), \
                patch_gui('cli_json', lambda *a, **k: None):
            page = self.page()
            page.load()
        lines = page._state_lines()
        self.assertEqual(set(lines), {'look', 'library', 'playing', 'installing', 'alerts',
                                      'accounts'})
        self.assertIn("repacks off", lines['installing'])
        self.assertIn("No SteamGridDB key", lines['accounts'])
        self.assertIn(" of 4 on", lines['alerts'])          # the repack alerts are gone
        self.assertEqual(page.overview.lines['installing'].text(), lines['installing'])
        worth = page.overview.worth
        self.assertFalse(worth.isHidden())
        self.assertEqual([r.title.text() for r in page.overview.worth_rows if r.available],
                         ["No SteamGridDB key"])
        page.key.setText("abc")
        page.gdb_enabled.setChecked(True)               # Deals on, no token
        page.repacks.setChecked(True)
        page.tor_client.setCurrentIndex(page.tor_client.findData('transmission'))
        page.set_torrent_problem("connection refused")
        page.show_update({'title': "Nexus 9.9 is out", 'detail': "Notes", 'button': "Update",
                          'enabled': True})
        shown = [r for r in page.overview.worth_rows if r.available]
        self.assertEqual([r.title.text() for r in shown],
                         ["Nexus 9.9 is out", "The torrent client didn't answer",
                          "Deals is on without a Game-db token"])     # three at most
        opened = []
        page.overview.wanted.connect(lambda c, r: opened.append((c, r)))
        shown[1].button.click()
        self.assertEqual(opened, [('installing', 'torrent_test')])
        page.gdb_enabled.setChecked(False)
        page.set_torrent_problem(None)
        page.show_update(None)
        self.assertTrue(worth.isHidden())               # nothing to see to

    def test_narrow_settings_folds_to_a_rail_and_one_column(self):
        page = self.page()
        page.resize(1200, 700)
        page._set_compact(False)
        grid = page.overview.grid
        self.assertEqual(grid.getItemPosition(grid.indexOf(page.overview.cards['library']))[:2],
                         (0, 1))
        page.resize(900, 700)
        page._set_compact(page.width() < page.COMPACT_BELOW)
        self.assertEqual(page.nav.width(), page.RAIL_W)
        self.assertEqual(page.nav_btns['installing'].text(), "")
        self.assertEqual(page.nav_btns['installing'].toolTip(), "Installing")
        self.assertEqual(grid.getItemPosition(grid.indexOf(page.overview.cards['library']))[:2],
                         (1, 0))


@unittest.skipIf(nx is None, "PyQt6 not available")
class GogSettings(unittest.TestCase):
    """w-201: Settings → Accounts → GOG. The page asks the CLI (--gog-status),
    never GOG; the pasted code goes to --gog-sign-in on stdin."""
    CODE = 'fakeCODE-1234_abcd'

    def setUp(self):
        from tests.patching import patch_gui
        from nexus.gui.config import load_config
        base = load_config()
        self.calls = []
        for p in (patch_gui('cli_json', self.fake_cli),
                  patch_gui('load_config', lambda: dict(base)),
                  patch_gui('save_config', lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)

    def fake_cli(self, args, callback, *a, **k):
        self.calls.append((list(args), callback, k))

    def page(self, cleanup=True):
        page = nx.SettingsPage()
        if cleanup:
            self.addCleanup(page.deleteLater)
        page.load()
        return page

    def answer(self, flag, data, err=''):
        hit = [c for c in self.calls if flag in c[0]]
        self.assertTrue(hit, flag)
        hit[-1][1](data, err)

    def test_gog_rows_follow_status(self):
        page = self.page()
        self.assertIn('accounts.gog', page.groups)
        self.assertFalse(page.groups['accounts.gog'].config_backed)
        self.answer('--gog-status', {'signed_in': False, 'synced_at': None, 'count': 0,
                                     'error': None})
        self.assertTrue(page.gog_code_row.available)
        self.assertTrue(page.gog_open_row.available)
        self.assertFalse(page.gog_status_row.available)
        self.assertFalse(page.gog_out_row.available)
        self.assertEqual(page.gog_code.echoMode(), page.gog_code.EchoMode.Password)
        self.answer('--gog-status', {'signed_in': True, 'synced_at': 1700000000.0, 'count': 3,
                                     'error': None})
        self.assertFalse(page.gog_code_row.available)
        self.assertFalse(page.gog_open_row.available)
        self.assertTrue(page.gog_status_row.available)
        self.assertTrue(page.gog_out_row.available)
        self.assertIn("3 games", page.gog_status_row.desc.text())
        self.answer('--gog-status', {'signed_in': True, 'synced_at': 1700000000.0, 'count': 3,
                                     'error': {'kind': 'auth', 'message': 'Sign in to GOG again',
                                               'at': 1.0}})
        self.assertTrue(page.gog_code_row.available)            # paste a new code
        self.assertIn("Sign in to GOG again", page.gog_status_row.error.text())
        # Sync now queues a job; Sign out asks the CLI
        sent = Calls()
        page.request.connect(sent.add)
        page.gog_sync.click()
        self.assertEqual(sent[-1][0], ['--gog-sync'])
        page.gog_out.click()
        self.assertEqual(self.calls[-1][0], ['--gog-sign-out', '--json'])
        # signed out: the owned GOG rows leave the Library at once
        from tests.patching import patch_gui
        stale = Calls()
        page.library_stale.connect(stale.add)
        with patch_gui('cli_cache_clear') as cleared:
            self.calls[-1][1](None, "boom")                     # failed: nothing changes
            self.assertEqual((stale, cleared.call_count), ([], 0))
            self.calls[-1][1]({'signed_in': False}, '')
        self.assertEqual((stale, cleared.call_count), ([()], 1))
        self.assertTrue(page.gog_code_row.available)

    def test_connect_sends_code_on_stdin(self):
        page = self.page(cleanup=False)                         # deleted below
        sent = Calls()
        page.request.connect(sent.add)
        page.gog_code.setText('  ')
        page.gog_connect.click()
        self.assertFalse([c for c in self.calls if '--gog-sign-in' in c[0]])   # nothing typed
        page.gog_code.setText(self.CODE)
        page.gog_connect.click()
        args, cb, kw = next(c for c in self.calls if '--gog-sign-in' in c[0])
        self.assertEqual(args, ['--gog-sign-in', '--json'])
        self.assertNotIn(self.CODE, ' '.join(args))
        self.assertEqual(kw.get('stdin'), self.CODE.encode())
        self.assertEqual(page.gog_code.text(), '')              # cleared at once
        cb(None, "GOG sign-in failed (HTTP 400)")
        self.assertIn("HTTP 400", page.gog_code_row.error.text())
        self.assertEqual(sent, [])
        cb({'signed_in': True, 'user_id': '4800000000000001'}, '')
        self.assertEqual(sent[-1][0], ['--gog-sync'])
        page.deleteLater()
        from tests.test_gui_layout import flush_deletes
        flush_deletes()
        cb({'signed_in': True}, '')                              # the page is gone: no crash


@unittest.skipIf(nx is None, "PyQt6 not available")
class Setup(unittest.TestCase):
    """The install count ask on setup's last step (w-102)."""

    def page(self, config=None):
        page = setup.SetupPage()
        self.addCleanup(page.deleteLater)
        with mock.patch.object(setup, 'cli_json'):
            page.open(config or {}, {})
        return page

    def test_stats_unanswered_writes_nothing(self):
        page = self.page()
        self.assertIsNone(page.stats.currentData())          # neither card picked
        self.assertFalse(any(b.isChecked() for b in page.stats.group.buttons()))
        updates, _ = page.answers_now()
        self.assertNotIn(('stats', 'count'), updates)
        finished = []
        page.finished.connect(lambda u, o: finished.append(u))
        page.stats.group.button(page.stats.findData(True)).click()
        page._skip()                                          # Skip setup keeps nothing
        self.assertEqual(finished, [{}])
        updates, _ = page.answers_now()
        self.assertIs(updates[('stats', 'count')], True)
        page.stats.group.button(page.stats.findData(False)).click()
        self.assertIs(page.answers_now()[0][('stats', 'count')], False)

    def test_setup_again_shows_the_answer_and_can_clear(self):
        page = self.page({'stats_count': False})
        self.assertIs(page.stats.currentData(), False)
        self.assertNotIn(('stats', 'count'), page.answers_now()[0])     # unchanged
        with mock.patch.object(setup, 'cli_json'):
            page.open({}, {})
        self.assertIsNone(page.stats.currentData())

    def test_what_is_sent_asks_the_cli_when_opened(self):
        page = self.page()
        calls = []
        with mock.patch.object(setup, 'cli_json', lambda args, cb, *a, **k: calls.append(args)
                               or cb({'payload': {'schema': 1, 'os': 'fedora'}}, '')):
            page.stats_what.set_open(True, remember=False)
        self.assertEqual(calls, [['--stats-preview', '--json']])
        self.assertIn('"os": "fedora"', page.stats_text.text())


@unittest.skipIf(nx is None, "PyQt6 not available")
class SettingsUnpack(unittest.TestCase):
    """w-215: the switch for unpacking GOG installers with innoextract."""

    def page(self, config=None):
        from nexus.gui.config import load_config
        from tests.patching import patch_gui
        base = {**load_config(), **(config or {})}
        self.saved = []
        for p in (patch_gui('save_config', self.saved.append),
                  patch_gui('load_config', lambda: dict(base)),
                  patch_gui('cli_json', lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        page = nx.SettingsPage()
        self.addCleanup(page.deleteLater)
        page.load()
        return page

    def test_switch_writes_install_unpack(self):
        with linux():
            page = self.page()
            self.assertFalse(page.unpack.isChecked())             # off unless asked for
            self.assertTrue([k for k in page.rows if k.endswith('.unpack')])
            page.unpack.setChecked(True)
            self.assertEqual(self.saved[-1].get(('install', 'unpack')), 'extract')
        with linux():
            page = self.page({'install_unpack': 'extract'})
            page.unpack.setChecked(False)
            self.assertEqual(self.saved[-1].get(('install', 'unpack')), 'run')

    def test_loads_from_config(self):
        with linux():
            self.assertTrue(self.page({'install_unpack': 'extract'}).unpack.isChecked())

    def test_hidden_on_windows(self):
        with windows():
            page = self.page()
            self.assertFalse(hasattr(page, 'unpack'))
            self.assertFalse([k for k in page.rows if k.endswith('.unpack')])


def tearDownModule():
    if nx is not None:
        check_no_leaked_windows()
