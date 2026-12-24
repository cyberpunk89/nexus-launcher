"""w-302: the layers stay apart. Modules both sides share never import the
CLI or the window, the CLI never imports Qt or the window, and only
nexus.platform asks which system this is."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / 'nexus'
# (module, the CLI module it asks) -> why. Add one only with a reason.
ALLOWED = {
    ('nexus.localdeals', 'nexus.cli.friends'): "which Steam account is yours: cli/steam decides",
    ('nexus.steamowned', 'nexus.cli.friends'): "the same account and key, and Steam's error handling",
    ('nexus.report.sysinfo', 'nexus.cli.config'): "the folder doctor_checks needs",
    ('nexus.report.sysinfo', 'nexus.cli.doctor'): "a report shows Doctor's own rows",
}
# Qt outside nexus/gui: only inside a function, and never needed.
QT_OPTIONAL = {'nexus.cli.sunshine'}            # converts a cover; ImageMagick else


def modules():
    for p in sorted(ROOT.rglob('*.py')):
        parts = p.relative_to(ROOT.parent).with_suffix('').parts
        pkg = parts[:-1]
        yield '.'.join(pkg if parts[-1] == '__init__' else parts), pkg, ast.parse(p.read_text('utf-8'))


def imported(pkg, tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            yield from (a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            base = '.'.join(pkg[:len(pkg) - n.level + 1]) if n.level else ''
            mod = '.'.join(x for x in (base, n.module) if x)
            yield mod
            yield from (f'{mod}.{a.name}' for a in n.names)


def side(name):
    return next((s for s in ('nexus.cli', 'nexus.gui') if name == s or name.startswith(s + '.')),
                None)


class Layers(unittest.TestCase):
    def test_who_imports_whom(self):
        used = set()
        for mod, pkg, tree in modules():
            mine = side(mod)
            for name in imported(pkg, tree):
                if (mine != 'nexus.gui' and name.split('.')[0] == 'PyQt6'
                        and mod not in QT_OPTIONAL):
                    self.fail(f"{mod} imports Qt; only nexus/gui may")
                if not (their := side(name)) or their == mine or mine == 'nexus.gui':
                    continue
                hit = next((k for k in ALLOWED if k[0] == mod and name.startswith(k[1])), None)
                if hit is None and any(k[0] == mod and k[1].startswith(name) for k in ALLOWED):
                    continue                    # `from nexus.cli import friends`: its first half
                self.assertIsNotNone(hit, f"{mod} imports {name}")
                used.add(hit)
        self.assertEqual(set(ALLOWED) - used, set(), "no longer needed: remove")

    def test_only_nexus_platform_asks_which_system_this_is(self):
        for mod, _pkg, tree in modules():
            if mod.startswith('nexus.platform') or mod == 'nexus.features':
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                    self.assertNotIn((n.value.id, n.attr), {('os', 'name'), ('sys', 'platform')},
                                     f"{mod}:{n.lineno}: use nexus.platform or features.has")


if __name__ == '__main__':
    unittest.main()
