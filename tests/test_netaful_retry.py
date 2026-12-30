"""ネタフルの記事取得で、JSONでない応答が返ったときの記録とやり直し(ネットワーク不使用)。"""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fetch_netaful_reviews as f  # noqa: E402

HTML = (b"<!DOCTYPE html><html><head><title>One\n moment</title></head></html>",
        {"Content-Type": "text/html", "Server": "cloudflare", "Set-Cookie": "secret=1"})
OK = (b"[]", {"Content-Type": "application/json", "X-WP-TotalPages": "1"})


class TestNonJsonResponse(unittest.TestCase):
    def setUp(self):
        f._blocked = False
        self.addCleanup(setattr, f, "_blocked", False)

    def run_pages(self, responses, pages):
        """pages 回分のページを取り、(結果の一覧, 待った秒数の一覧, 要求の回数, ログ) を返す。"""
        results, err = [], io.StringIO()
        with mock.patch.object(f, "http_get", side_effect=responses) as get, \
                mock.patch.object(f.time, "sleep") as sleep, contextlib.redirect_stderr(err):
            for page in range(1, pages + 1):
                try:
                    f.fetch_tag_page_with_retry(1, page, 10)
                    results.append("ok")
                except json.JSONDecodeError as e:
                    results.append(str(e))
        return results, [c.args[0] for c in sleep.call_args_list], get.call_count, err.getvalue()

    def test_title_and_headers_are_recorded_without_cookie(self):
        results, _, _, log = self.run_pages([HTML] * 3, 1)
        for text in (results[0], log):
            self.assertIn("title: 'One moment'", text)
            self.assertIn("server=cloudflare", text)
            self.assertNotIn("secret", text)

    def test_after_one_page_gives_up_the_rest_try_once(self):
        results, waits, calls, _ = self.run_pages([HTML] * 5, 3)
        self.assertEqual(waits, [30, 90])  # 待つのは最初のページだけ
        self.assertEqual(calls, 5)
        self.assertNotIn("ok", results)

    def test_success_restores_normal_retry(self):
        results, waits, calls, _ = self.run_pages([HTML] * 3 + [OK, HTML, OK], 3)
        self.assertEqual(results[1:], ["ok", "ok"])
        self.assertEqual(waits, [30, 90, 30])
        self.assertEqual(calls, 6)


if __name__ == "__main__":
    unittest.main()
