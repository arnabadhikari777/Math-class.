import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SelectAllUsable(unittest.TestCase):
    def test_selecting_does_not_rebuild_the_list(self):
        r = subprocess.run(["node", os.path.join(HERE, "js", "hqg_select_all.test.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
