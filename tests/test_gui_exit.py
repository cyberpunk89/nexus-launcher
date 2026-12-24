"""Quitting while a background read still runs must not abort the process."""

import subprocess
import sys
import unittest
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    import PyQt6.QtWidgets  # noqa: F401
except ImportError:
    PyQt6 = None

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = """
import time
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from nexus.gui.jobs import in_thread

def read():
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        pass
for _ in range(3):
    in_thread(read, lambda *a: None)
time.sleep(0.02)
"""


@unittest.skipIf(PyQt6 is None, "PyQt6 not available")
class Exit(unittest.TestCase):
    def test_a_read_still_running_at_exit(self):
        import os
        got = subprocess.run([sys.executable, '-c', SCRIPT], cwd=ROOT, capture_output=True,
                             text=True, timeout=60,
                             env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
        self.assertEqual(got.returncode, 0, got.stderr[-800:])


if __name__ == '__main__':
    unittest.main()
