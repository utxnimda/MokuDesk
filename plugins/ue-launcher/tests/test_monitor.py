import http.client
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ue_launcher.monitor import Monitor


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [{"id": "1", "label": "Win <test>", "status": "running",
                       "detail": "<img>", "logs": ["A & B", "<script>alert(1)</script>"]}]
        self.monitor = Monitor(lambda: self.tasks)
        self.addCleanup(self.monitor.close)
        self.url = urlsplit(self.monitor.url())

    def request(self, method="GET", path=None, host=None):
        connection = http.client.HTTPConnection(self.url.hostname, self.url.port, timeout=2)
        try:
            connection.request(method, path or self.url.path, headers={"Host": host or self.url.netloc})
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode()
        finally:
            connection.close()

    def test_read_only_scoped_html_and_live_snapshot(self):
        self.assertEqual(self.url.hostname, "127.0.0.1")
        self.assertEqual(self.url.geturl(), self.monitor.url())
        status, headers, body = self.request()
        self.assertEqual(status, 200)
        self.assertIn("Win &lt;test&gt;", body)
        self.assertIn("&lt;img&gt;", body)
        self.assertIn("A &amp; B\n&lt;script&gt;", body)
        self.assertIn("进行中", body)
        self.assertIn("http-equiv=\"refresh\"", body)
        self.assertNotIn("<script>", body)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.tasks.clear()
        self.assertIn("暂无任务", self.request()[2])

    def test_bad_token_host_and_methods(self):
        self.assertEqual(self.request(path="/")[0], 404)
        self.assertEqual(self.request(path=self.url.path + "?debug=1")[0], 404)
        self.assertEqual(self.request(host="localhost")[0], 403)
        self.assertEqual(self.request(host="attacker.invalid")[0], 403)
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            status, headers, body = self.request(method)
            self.assertEqual((status, headers["Allow"], body), (405, "GET", ""))

    def test_close_and_separate_sessions(self):
        other = Monitor(lambda: [])
        self.addCleanup(other.close)
        self.assertNotEqual(urlsplit(other.url()).path, self.url.path)
        self.monitor.close()
        self.monitor.close()
        with self.assertRaises(RuntimeError):
            self.monitor.url()
        with self.assertRaises(OSError):
            self.request()
        unopened = Monitor(lambda: [])
        unopened.close()
        with self.assertRaises(RuntimeError):
            unopened.url()


if __name__ == "__main__":
    unittest.main()
