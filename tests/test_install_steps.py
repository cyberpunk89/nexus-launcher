"""w-307: the steps installs and uninstalls are made of, one at a time. What a
whole install or uninstall does: test_install_flow, test_install_win,
test_nexus_cli and test_game_management."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import cleanup  # noqa: E402
from nexus.cli import install, install_win, installsteps as S, uninstall as U  # noqa: E402
from tests.patching import patch_cli  # noqa: E402


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        self.report = mock.Mock()
        self.repack = self.t / 'Tin Harbour [FitGirl Repack]'
        self.repack.mkdir()

    def use(self, *patches):
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def args(self, **kw):
        return SimpleNamespace(**{
            'repack_dir': str(self.repack), 'name': None, 'yes': True, 'force': False,
            'unattended': False, 'interactive': False, 'verify': False, 'log': False,
            'debug': False, 'trash_repack': False, 'skip_mem_check': False,
            'skip_disk_check': False, 'ignore_safety': True, **kw})

    def job(self, **kw):
        return S.make_job(self.args(**kw), self.t / 'Games', self.report, self.repack)

    def run_step(self, fn, *a, code=None, answers=(), **kw):
        """(result, what it printed); `code`: it must exit with that."""
        out, got, left = io.StringIO(), None, list(answers)

        def typed(_prompt):
            if not left:
                raise EOFError
            return left.pop(0)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch('builtins.input', typed):
            if code is None:
                got = fn(*a, **kw)
            else:
                with self.assertRaises(SystemExit) as e:
                    fn(*a, **kw)
                self.assertEqual(e.exception.code, code)
        return got, out.getvalue()


class Shared(_Case):
    def test_answers(self):
        for typed, yes in (('y', True), (' YES ', True), ('', False), ('no', False)):
            self.assertIs(self.run_step(S.said_yes, '?', answers=[typed])[0], yes, typed)
        self.assertIsNone(self.run_step(S.ask, '?')[0])         # nobody there
        self.assertIs(self.run_step(S.said_yes, '?')[0], False)

    def test_open_repack_needs_a_folder(self):
        self.run_step(S.open_repack, self.args(repack_dir=str(self.t / 'no')), self.report, code=1)
        self.report.begin.assert_not_called()
        self.assertEqual(self.run_step(S.open_repack, self.args(), self.report)[0],
                         self.repack.resolve())
        self.report.begin.assert_called_once()

    def test_a_job_takes_the_name_given_and_the_slug_rule(self):
        job = S.make_job(self.args(name='Moss Lantern', interactive=True), self.t, self.report,
                         self.repack, slug_for=str.upper)
        self.assertEqual((job.name, job.slug, job.unattended),
                         ('Moss Lantern', 'MOSS-LANTERN', False))
        self.assertEqual(job.game_dir, self.t / 'MOSS-LANTERN')
        self.assertEqual(self.report.slug, 'MOSS-LANTERN')

    def test_verify_stops_on_a_bad_file_and_is_off_by_default(self):
        with patch_cli('verify_bins', return_value=False) as v:
            self.run_step(S.verify, self.job(), '1/4')
            v.assert_not_called()
            self.run_step(S.verify, self.job(verify=True), '1/4', code=1)

    def test_no_setup_exe_stops(self):
        self.run_step(S.the_setup, self.job(), code=1)

    def test_no_memory_or_no_room_stops(self):
        with patch_cli('preflight_hard_memory_check', return_value=False, home='repack'):
            self.run_step(S.check_room, self.job(), code=1)
        with patch_cli('preflight_hard_memory_check', return_value=True, home='repack'), \
                patch_cli('preflight_hard_disk_check', return_value=False, home='repack'), \
                patch_cli('refuse_low_disk', home='repack') as refuse:
            self.run_step(S.check_room, self.job())
        refuse.assert_called_once_with(self.report)

    def test_force_renames_and_never_deletes(self):
        job = self.job(force=True)
        self.assertIs(self.run_step(S.move_old_aside, job)[0], False)       # nothing there
        job.game_dir.mkdir(parents=True)
        (job.game_dir / 'save').write_text('mine')
        self.assertIs(self.run_step(S.move_old_aside, self.job())[0], False)  # not asked to
        self.assertIs(self.run_step(S.move_old_aside, job)[0], True)
        old, = job.base.iterdir()
        self.assertIn('.old-', old.name)
        self.assertEqual((old / 'save').read_text(), 'mine')

    def test_an_unfinished_install_resumes_without_force(self):
        job, kept = self.job(), {}
        self.use(patch_cli('_install_session', home='repack'),
                 patch_cli('write_incomplete_marker', lambda d, m: kept.update(m)))
        with mock.patch('sys.argv', ['nexus-cli', str(self.repack), '--force', '--yes']):
            S.mark_unfinished(job)
        self.assertEqual(kept['argv'], [str(job.repack_dir), '--yes'])

    def test_say_found_picks_the_largest_and_offers_three(self):
        exes = [(9 - n, self.t / f'{n}.exe') for n in range(5)]
        exe, out = self.run_step(S.say_found, self.job(), exes, self.t)
        self.assertEqual(exe, self.t / '0.exe')
        event = json.loads(next(ln for ln in out.splitlines()
                                if ln.startswith('@nexus exe-candidates ')).split(' ', 2)[2])
        self.assertEqual(len(event['candidates']), 3)

    def test_the_repack_is_trashed_only_when_wanted_and_setup_ended_well(self):
        trashed = []
        self.use(mock.patch.object(cleanup, 'trash', trashed.append))
        self.run_step(S.finish_repack, self.job(), 0, {}, False, "Trash")
        self.run_step(S.finish_repack, self.job(trash_repack=True), 1, {}, False, "Trash")
        self.assertEqual(trashed, [])
        self.run_step(S.finish_repack, self.job(), 0, {'trash_repack': True}, False, "Trash")
        self.assertEqual(trashed, [self.repack])
        self.assertEqual(self.report.installed.call_count, 3)


class Linux(_Case):
    def prefix(self, **kw):
        return install.Prefix(**{'path': self.t / 'pfx', 'runner': 'wine', 'proton': None,
                                 'label': 'Wine (system)', 'env': {}, **kw})

    def test_a_folder_name_wine_breaks_on_asks_first(self):
        bad = self.t / 'Dust & Stone'
        self.assertEqual(self.run_step(install._warn_bad_path, self.args(), self.repack)[1], '')
        self.run_step(install._warn_bad_path, self.args(yes=False), bad, code=0)
        self.assertIn('WARNING', self.run_step(install._warn_bad_path, self.args(yes=False), bad,
                                               answers=['y'])[1])

    def test_the_runner_sets_its_environment(self):
        proton = self.t / 'GE' / 'proton'
        for runner, label, data in (('umu', 'umu-run + GE', False), ('proton', 'GE', True),
                                    ('wine', 'Wine (system)', False)):
            with patch_cli('find_proton', return_value=proton), \
                    patch_cli('select_runner', return_value=runner):
                p = install._choose_runner(self.args(), self.t / 'g')
            self.assertEqual((p.label, 'STEAM_COMPAT_DATA_PATH' in p.env), (label, data))
            self.assertEqual(p.env['WINEPREFIX'], str(self.t / 'g' / 'pfx'))

    def test_a_used_prefix_is_kept_only_after_yes(self):
        pfx = self.prefix()
        with patch_cli('init_prefix') as init, patch_cli('latest_save_backup', return_value=None):
            self.assertIs(self.run_step(install._prepare_prefix, self.job(), pfx)[0], False)
            init.assert_called_once()
            (pfx.path / 'drive_c').mkdir(parents=True)
            self.assertIs(self.run_step(install._prepare_prefix, self.job(), pfx)[0], True)
            self.run_step(install._prepare_prefix, self.job(yes=False), pfx, code=0)
            init.assert_called_once()

    def test_a_killed_setup_is_tried_again_a_few_times(self):
        tries = []

        def run(*a, **k):
            tries.append(1)
            return -9 if len(tries) < 2 else 0
        report = mock.MagicMock()
        self.use(patch_cli('browser_muted', lambda *a: contextlib.nullcontext()),
                 patch_cli('run_installer', run), mock.patch.object(S, 'check_room'))
        job = self.job()
        job.report = report
        step = (install._run_setup_exe, job, self.prefix(), self.repack / 'setup.exe', None, False)
        self.assertEqual(self.run_step(*step)[0], 0)
        self.assertEqual(len(tries), 2)
        with patch_cli('run_installer', return_value=-9) as always:
            self.run_step(*step, code=1)
        self.assertEqual(always.call_count, install.MAX_SETUP_RETRIES + 1)

    def test_no_game_exits_and_offers_the_setup_window_after_a_silent_try(self):
        out = self.run_step(install._no_game, self.job(), self.prefix(), silent=True, code=1)[1]
        self.assertIn('@nexus retry-interactive', out)
        self.assertIn("current runner is 'Wine (system)'", out)


class Windows(_Case):
    def test_a_declined_prompt_leaves_nothing(self):
        job = self.job()
        job.game_dir.mkdir(parents=True)
        self.run_step(install_win._declined, job, True, code=1)
        self.assertFalse(job.game_dir.exists())
        self.report.failed.assert_called_once_with('uac')

    def test_not_installed_says_which_way_it_failed(self):
        for has_exe, taken, words, retry in ((False, False, 'NO GAME EXECUTABLE', True),
                                             (True, True, 'Defender removed', False)):
            out = self.run_step(install_win._not_installed, self.job(), self.t / 'log',
                                has_exe, taken, code=1)[1]
            self.assertIn(words, out)
            self.assertIs('@nexus retry-interactive' in out, retry)


class Uninstall(_Case):
    def game(self, **kw):
        d = self.t / 'g'
        d.mkdir(exist_ok=True)
        return U._Game(**{'slug': 'g', 'entry': {'slug': 'g'}, 'dir': d,
                          'desktop': self.t / 'g.desktop', 'artwork': None, 'launcher': None,
                          'unins': None, 'baseline': self.t / 'g.json', 'snaps': [], **kw})

    def test_a_running_game_or_steam_stops_it(self):
        self.use(patch_cli('game_has_steam_shortcut', return_value=True, home='sunshine'))
        with patch_cli('game_processes', return_value=[1], home='sunshine'):
            self.run_step(U._refuse_if_in_use, self.game(), True, code=2)
        with patch_cli('game_processes', return_value=[], home='sunshine'), \
                patch_cli('steam_is_running', return_value=True):
            self.run_step(U._refuse_if_in_use, self.game(), True, code=2)
        with patch_cli('game_processes', return_value=[], home='sunshine'), \
                patch_cli('steam_is_running', return_value=False):
            self.assertIs(self.run_step(U._refuse_if_in_use, self.game(), True)[0], True)

    def test_saves_are_backed_up_when_asked_or_told(self):
        g = self.game(save_hits=['s'])
        for yes, flag, typed, want in ((True, False, [], False), (True, True, [], True),
                                       (False, False, ['y'], True), (False, False, [], False)):
            self.assertIs(self.run_step(U._back_up_saves, g, yes, flag, answers=typed)[0], want)

    def test_snapshots_stay_unless_asked_for(self):
        g = self.game(snaps=[self.t / 'snaps' / '1'])
        for yes, flag, typed, want in ((True, False, [], False), (True, True, [], True),
                                       (False, False, ['y'], True), (False, False, [], False)):
            self.assertIs(self.run_step(U._drop_snapshots, g, yes, flag, answers=typed)[0], want)

    def test_a_backup_that_fails_stops_before_deleting(self):
        for result, asked, code in (((self.t, 1, ['x']), False, 1), (None, True, 1),
                                    (None, False, None), ((self.t, 1, []), True, None)):
            with patch_cli('backup_prefix_saves', return_value=result, home='savedata'):
                self.run_step(U._save_copy, self.game(), asked, code=code)

    def test_deletes_the_folder_and_what_is_ours(self):
        g = self.game(artwork=self.t / 'art', launcher=self.t / 'g.sh')
        g.artwork.mkdir()
        for p in (g.desktop, g.launcher, g.dir / 'game.exe'):
            p.write_text('x')
        with mock.patch.object(U.shutil, 'which', lambda n: None):
            self.assertEqual(U._delete_files(g), [])
        self.assertFalse([p for p in (g.desktop, g.launcher, g.dir, g.artwork) if p.exists()])

    def test_windows_leftovers_go_to_the_recycle_bin(self):
        g = self.game(entry={'platform': 'windows'})
        with mock.patch.object(U.platform, 'trash', side_effect=OSError('busy')) as trash, \
                mock.patch.object(U.shutil, 'which', lambda n: None):
            self.assertEqual(len(U._delete_files(g)), 1)
        trash.assert_called_once_with(g.dir)
        self.assertTrue(g.dir.exists())


if __name__ == '__main__':
    unittest.main()
