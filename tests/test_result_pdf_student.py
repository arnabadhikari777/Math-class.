# -*- coding: utf-8 -*-
"""Student result PDF: own sheet only, inline or download, hidden until the marks are released."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import sqlite3, unittest  # noqa: E401,E402
from appcase import AppCase  # noqa: E402


class StudentResultPdf(AppCase):
    def submitted(self, title):
        t, tid = self.published_test(title, n=2)
        cl = self.student(); self.begin(cl, tid)
        self.post(cl, f"/test/{tid}/submit", {})
        return cl, tid

    def test_view_download_and_page(self):
        cl, tid = self.submitted("PdfView")
        r = cl.get(f"/test/{tid}/result/pdf")
        self.assertEqual((r.status_code, r.mimetype, r.data[:5]), (200, "application/pdf", b"%PDF-"))
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        self.assertIn("no-store", r.headers["Cache-Control"])
        d = cl.get(f"/test/{tid}/result/pdf?download=1")
        self.assertTrue(d.headers["Content-Disposition"].startswith("attachment"))
        page = cl.get(f"/test/{tid}/result").get_data(as_text=True)
        for needle in ('id="rp"', "Download PDF", "result-pdf.js"):
            self.assertIn(needle, page)

    def test_access_rules(self):
        cl, tid = self.submitted("PdfRules")
        self.assertNotEqual(self.app.test_client().get(f"/test/{tid}/result/pdf").mimetype, "application/pdf")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE tests SET result_release='manual', results_released_at=NULL WHERE id=?", (tid,))
        r = cl.get(f"/test/{tid}/result/pdf")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('id="rp"', cl.get(f"/test/{tid}/result").get_data(as_text=True))
        self.assertEqual(cl.get("/test/999999/result/pdf").status_code, 404)


if __name__ == "__main__":
    unittest.main()
