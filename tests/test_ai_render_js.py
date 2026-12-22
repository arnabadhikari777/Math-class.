"""Runs the Node/jsdom tests of the shared AI renderer (real KaTeX + MathJax). Skipped when the Node packages are
missing:  npm install jsdom katex@0.16.9 mathjax-full@3.2.2   (anywhere on NODE_PATH)."""
import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")


def _modules():
    for base in [p for p in os.environ.get("NODE_PATH", "").split(os.pathsep) if p] + [os.path.join(ROOT, "node_modules")]:
        if all(os.path.isdir(os.path.join(base, m)) for m in ("jsdom", "katex", "mathjax-full")):
            return base
    return None


@unittest.skipUnless(NODE and _modules(), "node + jsdom + katex + mathjax-full are needed")
class AiRenderJs(unittest.TestCase):
    def run_js(self, name, marker):
        r = subprocess.run([NODE, os.path.join(ROOT, "tests", "js", name)], capture_output=True, text=True, timeout=240,
                           env=dict(os.environ, NODE_PATH=_modules()))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(marker, r.stdout)
        self.assertNotIn("FAIL", r.stdout)

    def test_renderer(self):
        self.run_js("ai-render.dom.test.js", "checks passed")

    def test_student_widget_with_maths_and_graph(self):
        self.run_js("ai-widget-math.dom.test.js", "WIDGET MATH OK")


if __name__ == "__main__":
    unittest.main()
