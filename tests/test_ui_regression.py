import shutil
import subprocess
import unittest
from pathlib import Path


class PanelTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for the panel regression test')
    def test_panel_handlers(self):
        subprocess.run(['node', 'tests/ui_regression.js'], check=True, timeout=15,
                       cwd=Path(__file__).resolve().parents[1])
