import os
import shutil
import subprocess

from odoo.tests import BaseCase, tagged

JS_TESTS = os.path.join(os.path.dirname(__file__), "js")


@tagged("post_install", "-at_install")
class TestIsianJs(BaseCase):
    """Uji JS murni layar Isi SPT (tests/js/*.test.mjs) ikut suite Odoo, jadi ikut berjalan di CI yang menjalankan uji
    modul. Dilewati bila Node.js tidak terpasang."""

    def test_node_unit_tests(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js tidak terpasang")
        files = sorted(os.path.join(JS_TESTS, name) for name in os.listdir(JS_TESTS) if name.endswith(".test.mjs"))
        self.assertTrue(files)
        # Berkas disebut satu per satu: Node 24 tidak lagi menerima folder sebagai argumen --test.
        result = subprocess.run([node, "--test", *files], capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
