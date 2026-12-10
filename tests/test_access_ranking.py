#!/usr/bin/env python3
"""アクセスランキングの取得・検証・突き合わせ・表示のテスト。ネットワークには一切行かない。"""

import datetime
import json
import re
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import access_ranking as ar  # noqa: E402
import generate_site as gs  # noqa: E402

JST = datetime.timezone(datetime.timedelta(hours=9))
NOW = datetime.datetime(2026, 12, 10, 8, 0, tzinfo=JST)


def payload(paths, site="sushi", generated_at="2026-12-10T06:00:00+09:00", extra=None):
    items = [{"rank": i, "path": p, **(extra or {})} for i, p in enumerate(paths, 1)]
    return {"version": 1, "site": site, "generated_at": generated_at,
            "period": {"start": "2026-12-03", "end": "2026-12-09"}, "items": items}


def product(n, chain="sushiro", name=None):
    return {"chain": chain, "product_id": str(n), "name": name or f"テストネタ{n}",
            "launch_date": "2026-12-01", "price": 200, "status": "active"}


class TestValidate(unittest.TestCase):
    def test_ok_and_drops_extra_fields(self):
        r = ar.validate(payload(["/items/sushiro-1.html"], extra={"views": 999}), NOW)
        self.assertEqual(r["items"], [{"rank": 1, "path": "/items/sushiro-1.html"}])
        self.assertNotIn("views", json.dumps(r))

    def test_other_site_rejected(self):
        self.assertIsNone(ar.validate(payload(["/items/a.html"], site="conbini"), NOW))

    def test_bad_shapes_rejected(self):
        for bad in (None, [], {}, {"version": 2}, {**payload([]), "items": "x"},
                    {**payload([]), "period": {"start": "x", "end": "y"}},
                    {**payload([]), "generated_at": "yesterday"}):
            self.assertIsNone(ar.validate(bad, NOW), bad)

    def test_old_data_rejected(self):
        old = payload(["/items/a.html"], generated_at="2026-11-25T06:00:00+09:00")
        self.assertIsNone(ar.validate(old, NOW))
        fresh = payload(["/items/a.html"], generated_at="2026-11-27T06:00:00+09:00")
        self.assertIsNotNone(ar.validate(fresh, NOW))

    def test_normalizes_paths_dedups_and_caps(self):
        r = ar.validate(payload(["/items/a.html?x=1", "/items/a.html", "/items/b/"] +
                                [f"/items/p{i}.html" for i in range(30)]), NOW)
        self.assertEqual(r["items"][0]["path"], "/items/a.html")
        self.assertEqual(r["items"][1]["path"], "/items/b")
        self.assertEqual(len(r["items"]), 20)
        self.assertEqual(len({i["path"] for i in r["items"]}), 20)


class TestUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "data" / "access_ranking.json"

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, url="https://example.invalid/r"):
        return {"ranking_url": url}

    def test_empty_url_does_not_fetch(self):
        def boom(*a, **k):
            raise AssertionError("fetched")
        msg = ar.update(self.cfg(""), self.path, NOW, fetcher=boom)
        self.assertIn("機能オフ", msg)
        self.assertFalse(self.path.exists())

    def test_success_saves(self):
        ar.update(self.cfg(), self.path, NOW, fetcher=lambda u, ua: payload(["/items/sushiro-1.html"]))
        self.assertEqual(ar.load_saved(self.path, NOW)["items"][0]["path"], "/items/sushiro-1.html")

    def test_failure_keeps_saved_file(self):
        ar.update(self.cfg(), self.path, NOW, fetcher=lambda u, ua: payload(["/items/sushiro-1.html"]))
        before = self.path.read_text(encoding="utf-8")

        def fail(u, ua):
            raise OSError("down")
        msg = ar.update(self.cfg(), self.path, NOW, fetcher=fail)
        self.assertIn("失敗", msg)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_wrong_site_not_saved(self):
        ar.update(self.cfg(), self.path, NOW, fetcher=lambda u, ua: payload(["/x"], site="other"))
        self.assertFalse(self.path.exists())

    def test_old_data_not_saved(self):
        old = payload(["/items/a.html"], generated_at="2026-11-01T06:00:00+09:00")
        ar.update(self.cfg(), self.path, NOW, fetcher=lambda u, ua: old)
        self.assertFalse(self.path.exists())

    def test_load_saved_missing_broken_old(self):
        self.assertIsNone(ar.load_saved(self.path, NOW))
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{broken", encoding="utf-8")
        self.assertIsNone(ar.load_saved(self.path, NOW))
        self.path.write_text(json.dumps(payload(["/items/a.html"], generated_at="2026-11-01T06:00:00+09:00")),
                             encoding="utf-8")
        self.assertIsNone(ar.load_saved(self.path, NOW))

    def test_main_never_raises_even_with_bad_config(self):
        # ネットワークには行かない(update を差し替える)。どんな例外でも終了コードは 0
        with mock.patch.object(ar, "update", side_effect=RuntimeError("boom")):
            self.assertEqual(ar.main(), 0)

    def test_config_points_to_this_sites_ranking(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(cfg["ranking_url"].endswith("/ranking/sushi.json"))


class TestMatchAndRender(unittest.TestCase):
    def setUp(self):
        self.items = [product(n) for n in range(1, 30)]
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "r.json"

    def tearDown(self):
        gs.set_ranking([])
        self.tmp.cleanup()

    def save(self, paths):
        self.path.write_text(json.dumps(payload(paths)), encoding="utf-8")

    def test_missing_paths_dropped_and_ranks_renumbered(self):
        self.save(["/items/sushiro-1.html", "/chains/sushiro/", "/items/sushiro-999.html", "/items/sushiro-2.html", "/"])
        entries, period = gs.build_ranking(self.items, NOW, self.path)
        self.assertEqual([(r, it["product_id"]) for r, it in entries], [(1, "1"), (2, "2")])
        self.assertEqual(period, "12月3日〜12月9日")

    def test_ended_dropped_regular_kept(self):
        items = [product(1), {**product(2), "status": "ended"}, {**product(3), "is_regular": True}]
        self.save(["/items/sushiro-1.html", "/items/sushiro-2.html", "/items/sushiro-3.html"])
        entries, _ = gs.build_ranking(items, NOW, self.path)
        self.assertEqual([(r, it["product_id"]) for r, it in entries], [(1, "1"), (2, "3")])

    def test_top5_and_page20(self):
        self.save([f"/items/sushiro-{n}.html" for n in range(1, 26)])
        entries, period = gs.build_ranking(self.items, NOW, self.path)
        self.assertEqual(len(entries), 20)
        gs.set_ranking(entries, period)
        top = gs.render_ranking_top()
        self.assertEqual(len(re.findall(r'class="item[ "]', top)), 5)
        self.assertIn("よく見られているネタ（直近7日）", top)
        self.assertIn('href="/ranking/"', top)
        page = gs.render_ranking_page()
        self.assertEqual(len(re.findall(r'class="item[ "]', page)), 20)
        self.assertIn("1位", page)
        self.assertIn("12月3日〜12月9日", page)
        self.assertIn("毎日更新", page)

    def test_no_view_counts_in_output(self):
        self.path.write_text(json.dumps(payload(["/items/sushiro-1.html"], extra={"views": 98765, "pv": 4321})),
                             encoding="utf-8")
        entries, period = gs.build_ranking(self.items, NOW, self.path)
        gs.set_ranking(entries, period)
        out = gs.render_ranking_top() + gs.render_ranking_page()
        self.assertNotIn("98765", out)
        self.assertNotIn("4321", out)
        self.assertNotIn("回表示", out)

    def test_empty_ranking_shows_nothing(self):
        gs.set_ranking([])
        self.assertEqual(gs.render_ranking_top(), "")
        shell = gs.page_shell("t", "d", "<p>x</p>", "https://sushi.netaful.jp/")
        self.assertNotIn("/ranking/", shell)
        self.assertNotIn("/ranking/", gs.generate_sitemap(self.items, []))

    def test_no_saved_file_gives_empty(self):
        entries, period = gs.build_ranking(self.items, NOW, self.path)
        self.assertEqual((entries, period), ([], ""))

    def test_all_paths_missing_gives_empty(self):
        self.save(["/items/nope-1.html", "/chains/sushiro/"])
        self.assertEqual(gs.build_ranking(self.items, NOW, self.path), ([], ""))

    def test_footer_and_sitemap_when_enabled(self):
        self.save(["/items/sushiro-1.html"])
        entries, period = gs.build_ranking(self.items, NOW, self.path)
        gs.set_ranking(entries, period)
        self.assertIn('href="/ranking/">アクセスランキング</a>',
                      gs.page_shell("t", "d", "<p>x</p>", "https://sushi.netaful.jp/"))
        self.assertIn("<loc>https://sushi.netaful.jp/ranking/</loc>", gs.generate_sitemap(self.items, []))

    def test_card_without_rank_unchanged(self):
        self.assertNotIn("rank-no", gs.render_card(self.items[0]))
        self.assertIn('<div class="rank-no">3位</div>', gs.render_card(self.items[0], 3))


if __name__ == "__main__":
    unittest.main()
