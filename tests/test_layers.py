"""w-302: the layers stay apart. Modules both sides share never import the
CLI or the window, the CLI never imports Qt or the window, and only
nexus.platform asks which system this is."""

import ast
import unittest
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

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


class Sandboxed(unittest.TestCase):
    def test_every_test_file_moves_home_before_it_loads_nexus(self):
        """w-305: without tests.sandbox first, a test reads and writes the
        real ~/.config/nexus and ~/.local/share/nexus."""
        def names(node):
            for n in ast.walk(node):
                if isinstance(n, ast.Import):
                    yield from ((a.name, n.lineno) for a in n.names)
                elif isinstance(n, ast.ImportFrom):
                    yield n.module or '', n.lineno
        late = []
        for p in sorted(Path(__file__).parent.glob('test_*.py')):
            at = {}
            for name, line in names(ast.parse(p.read_text('utf-8'))):
                kind = 'sandbox' if name == 'tests.sandbox' else name.split('.')[0]
                at[kind] = min(line, at.get(kind, line))
            first = min((at[k] for k in ('nexus', 'test_gui_layout') if k in at), default=None)
            if 'sandbox' not in at or (first is not None and at['sandbox'] > first):
                late.append(p.name)
        self.assertEqual(late, [], "import tests.sandbox before anything from nexus")


if __name__ == '__main__':
    unittest.main()
