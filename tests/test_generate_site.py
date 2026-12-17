import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
import generate_site as g


def item(**kw):
    base = {
        "chain": "sushiro", "product_id": "9001", "name": "テストラテ", "category": "ビバレッジ",
        "price": 600, "price_max": 700, "price_note": "サイズにより異なります", "price_variants": None,
        "launch_date": "2026-09-02", "launch_date_source": "official_news",
        "news_title": "テストの見出し", "news_url": "https://news.example/p1", "news_date": "2026-08-30",
        "planned_end_text": None, "listed_at": None,
        "nutrition": {"kcal": 246, "protein_g": 5.9, "fat_g": 14.0, "carbs_g": 24.5, "sugar_g": 23.8,
                      "fiber_g": 0.7, "salt_g": 0.41, "other": {"飽和脂肪酸": "7.9g"}},
        "nutrition_label": "Tall", "nutrition_variants": None, "nutrition_note": "公式の値です",
        "nutrition_source": {"label": "テスト栄養ページ", "url": "https://nutrition.example/"},
        "allergens": {"contains": ["乳", "小麦"], "partial": [], "partial_meaning": "同じラインで製造しています"},
        "allergen_source": {"label": "テストアレルゲンページ", "url": "https://allergen.example/", "version_text": "2026年10月22日更新"},
        "allergen_note": None,
        "limited_kind": "期間限定", "stores_note": "お持ち帰り対象外",
        "official_url": "https://menu.sushiro.example/9001",
        "first_seen_at": "2026-11-03T07:00:00+09:00", "last_seen_at": "2026-11-03",
        "status": "on_sale", "ended_observed_at": None,
        "price_history": [{"date": "2026-11-03", "price": 600, "price_max": 700}],
    }
    base.update(kw)
    return base


class TestSeo(unittest.TestCase):
    def test_title_with_kcal(self):
        self.assertEqual(g.seo_title(item()), "スシロー「テストラテ」のカロリー・価格")

    def test_title_without_nutrition(self):
        self.assertEqual(g.seo_title(item(nutrition=None, chain="hamazushi", name="新作")),
                         "はま寿司「新作」の価格・販売期間")

    def test_description_has_chain_kcal_price(self):
        d = g.seo_description(item())
        self.assertIn("スシロー", d)
        self.assertIn("246kcal", d)
        self.assertIn("600〜700円", d)
        self.assertLessEqual(len(d), 200)

    def test_page_title_has_site_name(self):
        h = g.render_item_page(item())
        self.assertIn("<title>スシロー「テストラテ」のカロリー・価格｜回転寿司ポチ</title>", h)


class TestPrice(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(g.fmt_price(item(price=690, price_max=None)), "690円（税込）")
        self.assertEqual(g.fmt_price(item(price=530, price_max=590)), "530〜590円（税込）")
        self.assertEqual(g.fmt_price(item(price=4300, price_max=None)), "4,300円（税込）")
        self.assertEqual(g.fmt_price(item(price=570, price_max=None, price_from=True)), "570円〜（税込）")
        self.assertEqual(g.fmt_price(item(price=None)), "")

    def test_no_price_page_says_check_official(self):
        h = g.render_item_page(item(price=None, price_max=None, price_history=[]))
        self.assertIn("価格は公式サイトでご確認ください", h)

    def test_price_variants_table(self):
        h = g.render_item_page(item(price=4300, price_max=None, price_variants=[{"label": "販売価格", "price": 4300}, {"label": "宅配価格", "price": 5300}]))
        self.assertIn("宅配価格", h)
        self.assertIn("5,300円（税込）", h)


class TestPeriod(unittest.TestCase):
    def test_on_sale(self):
        self.assertEqual(g.period_text(item()), "2026-09-02〜 販売中")
        self.assertIn("終了予定", g.period_text(item(planned_end_text="お渡し期間：12月25日"), detailed=True))

    def test_ended(self):
        it = item(status="ended", ended_observed_at="2026-10-21")
        self.assertEqual(g.period_text(it), "2026-09-02〜2026-10-21")
        self.assertIn("消えたことを確認した日", g.period_text(it, detailed=True))

    def test_unknown_launch_uses_recording_start(self):
        self.assertIn("2026-11-03（記録開始日）", g.period_text(item(launch_date=None)))

    def test_kurasushi_listed_date_is_shown_as_site_listing_date(self):
        it = item(chain="kurasushi", launch_date=None, listed_at="2026-10-07")
        self.assertEqual(g.period_text(it), "2026-10-07（公式サイト掲載日）〜 販売中")
        self.assertEqual(g.effective_date(it), "2026-10-07")

    def test_relaunch_ignores_last_season_listed_date(self):
        it = item(chain="kurasushi", launch_date=None, listed_at="2025-10-07", relaunches=[{"ended_observed_at": "2025-12-01", "reappeared_at": "2026-10-05"}])
        self.assertIn("2026-10-05（記録開始日）", g.period_text(it))


class TestItemPage(unittest.TestCase):
    def test_no_description_quote_only_facts_and_links(self):
        h = g.render_item_page(item())
        self.assertNotIn("<blockquote", h)
        self.assertIn('href="https://menu.sushiro.example/9001"', h)  # 公式のメニューページ(リンクは1つ)
        self.assertNotIn('href="https://news.example/p1"', h.split("<p class='source'>")[1].split("</p>")[0])
        self.assertIn("・ <a", h.split("<p class='source'>")[1].split("</p>")[0])
        self.assertIn("公式ページを見る</a>", h)
        self.assertIn("出典：スシロー公式サイト（2026年11月3日時点）", h)

    def test_no_images_except_site_logo(self):
        h = g.render_item_page(item())
        for src in re.findall(r'<img[^>]*src="([^"]*)"', h):
            # サイトのロゴと、運営者自身のブログ(ネタフル)のレビュー記事のアイキャッチだけ。各社の公式画像は表示しない
            # カテゴリアイコン(自前のドット絵SVG)も可
            self.assertTrue(src == "/assets/logo.png" or src.startswith("/assets/icons/cat/")
                            or src.startswith("https://netaful.jp/"), src)
            for official in ("akindo-sushiro.co.jp", "kurasushi.co.jp", "hamazushi.com", "kappasushi.jp", "zensho.co.jp", "cmsimage"):
                self.assertNotIn(official, src)

    def test_nutrition_inline_for_few_other(self):
        h = g.render_item_page(item())
        self.assertIn("246kcal", h)
        self.assertIn("カロリー（Tall）", h)
        self.assertIn("飽和脂肪酸", h)
        self.assertNotIn("<details><summary>そのほかの栄養成分", h)

    def test_nutrition_details_for_many_other(self):
        other = {f"項目{i}": f"{i}mg" for i in range(10)}
        h = g.render_item_page(item(nutrition={"kcal": 520.0, "other": other}))
        self.assertIn("そのほかの栄養成分（10項目）", h)  # 栄養成分の表をもつ商品(今は使わないが表示は残してある)

    def test_kcal_only_variants_table(self):
        v = [{"label": "HOT Short", "nutrition": {"kcal": 231.0}}, {"label": "COLD Tall", "nutrition": {"kcal": 236.0}}]
        h = g.render_item_page(item(nutrition={"kcal": 231.0}, nutrition_variants=v, nutrition_label="HOT Short"))
        self.assertIn("HOT Short", h)
        self.assertIn("236kcal", h)

    def test_multi_column_variants(self):
        n = {"kcal": 200, "protein_g": 3.0, "fat_g": 5.0, "carbs_g": 30.0, "salt_g": 0.1}
        v = [{"label": "Short", "nutrition": n}, {"label": "Tall", "nutrition": {**n, "kcal": 250}}]
        h = g.render_item_page(item(nutrition_variants=v))
        self.assertIn("class='multi'", h)
        self.assertIn("<th>Short</th>", h)

    def test_missing_nutrition_points_to_official(self):
        h = g.render_item_page(item(nutrition=None, allergens=None))
        self.assertIn("カロリーは未取得です", h)
        self.assertIn("https://nutrition.example/", h)
        self.assertIn("アレルギー情報は公式サイトでご確認ください", h)
        self.assertIn("https://allergen.example/", h)

    def test_allergen_values_are_not_displayed(self):
        # 2026-12-04のオーナー決定で、アレルゲンの値は転記して表示しない(公式への案内だけ)
        h = g.render_item_page(item(allergens={"contains": ["卵"], "partial": [{"name": "えび", "mark": "△"}],
                                               "partial_meaning": "同じラインで製造しています"}))
        self.assertNotIn("アレルゲン（含む）", h)
        self.assertNotIn("条件つきの表示", h)
        self.assertIn("アレルギー情報は公式サイトでご確認ください", h)
        self.assertIn("https://allergen.example/", h)

    def test_price_history_only_when_changed(self):
        self.assertNotIn("価格の履歴", g.render_item_page(item()))
        hist = [{"date": "2026-11-03", "price": 600}, {"date": "2026-11-20", "price": 650, "price_max": 750}]
        h = g.render_item_page(item(price_history=hist, price=650))
        self.assertIn("価格の履歴", h)
        self.assertIn("650〜750円", h)

    def test_launch_date_note_only_when_unknown(self):
        self.assertNotIn("発売日は", g.render_item_page(item()))
        h = g.render_item_page(item(launch_date=None, news_url=None, news_title=None))
        self.assertIn("発売日は不明のため、記録を始めた日から表示しています", h)

    def test_ended_note_only_on_ended_items(self):
        self.assertNotIn("店頭ではまだ販売", g.render_item_page(item()))
        it = item(status="ended", ended_observed_at="2026-11-11")
        self.assertIn("店頭ではまだ販売していることもあります", g.render_item_page(it))

    def test_price_is_said_to_differ_by_store_on_every_item_page(self):
        for chain in ("sushiro", "kurasushi", "hamazushi", "kappasushi", "uobei"):
            h = g.render_item_page(item(chain=chain))
            self.assertRegex(h, r"店舗(により|によって)")
        self.assertIn("巣本店", g.render_item_page(item(chain="sushiro")))

    def test_ended_by_official_close_date_is_labelled(self):
        it = item(chain="kappasushi", status="ended", ended_observed_at="2026-11-11", ended_basis="official_close_date")
        self.assertNotIn("店頭ではまだ販売", g.render_item_page(it))
        self.assertIn("終了日は公式のメニューデータの販売終了日", g.period_text(it, detailed=True))

    def test_hamazushi_kcal_comes_from_the_pdf_and_says_so(self):
        h = g.render_item_page(item(chain="hamazushi"))
        self.assertIn("カロリーは公式のアレルゲン一覧表（PDF）の値です", h)

    def test_sushiro_sellout_note(self):
        it = item(chain="sushiro", planned_end_text="2026-11-08まで（完売次第終了）")
        h = g.render_item_page(it)
        self.assertIn("終了予定：2026-11-08まで（完売次第終了）", h)

    def test_season_history_and_relaunch_notes(self):
        it = item(seasons=[{"launch_date": "2025-11-01", "ended_observed_at": "2026-01-10"}],
                  relaunches=[{"ended_observed_at": "2026-01-10", "reappeared_at": "2026-11-02"}])
        h = g.render_item_page(it)
        self.assertIn("昨季の掲載：2025-11-01〜2026-01-10", h)
        self.assertIn("2026-11-02に公式サイトの一覧へ再び登場しました", h)

    def test_no_adsense_when_unset(self):
        from unittest import mock
        with mock.patch.dict(g.CONFIG, {"adsense_client_id": "", "adsense_ad_slot": "",
                                         "ga_measurement_id": ""}):
            h = g.render_item_page(item())
        self.assertNotIn("adsbygoogle", h)
        self.assertNotIn("googletagmanager", h)

    def test_block_order_facts_source_nutrition_notes(self):
        # 表 -> 出典 -> 栄養成分 -> ... -> 末尾「補足」(注意書き)。「補足と出典」は無い
        it = item(launch_date=None)  # 発売日不明の注意書きが末尾に出る
        h = g.render_item_page(it)
        nutrition = g.render_nutrition(it)
        self.assertTrue(nutrition)
        self.assertLess(h.index("<table class='facts'>"), h.index("<p class='source'>"))
        self.assertLess(h.index("<p class='source'>"), h.index(nutrition))
        self.assertLess(h.index(nutrition), h.index("<h2>補足</h2>"))
        self.assertLess(h.index("<h2>補足</h2>"), h.index("発売日は不明のため"))
        self.assertNotIn("補足と出典", h)
        self.assertEqual(h.count("<p class='source'>"), 1)

    def test_facts_table_rows(self):
        h = g.render_item_page(item(category="にぎり", stores_note="一部店舗では取り扱いません"))
        self.assertRegex(h, r"<th>販売期間</th><td>[^<]+</td>")
        self.assertIn("<th>カテゴリ</th><td>にぎり</td>", h)
        self.assertIn("<th>取り扱い</th><td>一部店舗では取り扱いません</td>", h)
        self.assertNotIn("<strong>販売期間：</strong>", h)
        self.assertNotIn("取り扱い：", h)
        h = g.render_item_page(item(category=None, stores_note=None))
        self.assertNotIn("<th>カテゴリ</th>", h)
        self.assertNotIn("<th>取り扱い</th>", h)

    def test_end_date_not_announced_row(self):
        # 終了日の情報が無いまま販売中の商品には「いつまで：公式発表が見当たりません」を出す(2026-12-04のオーナー決定)
        h = g.render_item_page(item())
        self.assertIn("<th>いつまで</th><td>公式発表が見当たりません</td>", h)
        # 終了日がある商品は販売期間の(終了予定:…)で足りるので出さない
        h = g.render_item_page(item(planned_end_text="2026年11月8日まで"))
        self.assertNotIn("<th>いつまで</th>", h)
        self.assertIn("終了予定", h)
        # 「完売次第終了」の商品も、販売期間の行にその旨が出るので出さない(二重表示にしない)
        h = g.render_item_page(item(planned_end_text="完売次第終了"))
        self.assertNotIn("<th>いつまで</th>", h)
        # planned_end_text が無くても period に終了日があれば出さない
        h = g.render_item_page(item(period={"start": "2026-09-02", "end": "2026-11-08",
                                            "sellout": False, "quantity": None}))
        self.assertNotIn("<th>いつまで</th>", h)
        # 終了済みの商品には出さない
        h = g.render_item_page(item(status="ended", ended_observed_at="2026-10-21"))
        self.assertNotIn("<th>いつまで</th>", h)

    def test_tail_heading_only_with_notes(self):
        h = g.render_item_page(item(seasons=[{"launch_date": "2025-11-01", "ended_observed_at": "2026-01-10"}]))
        self.assertIn("<h2>補足</h2>", h)
        self.assertLess(h.index("<p class='source'>"), h.index("<h2>補足</h2>"))
        h = g.render_item_page(item(seasons=[], nutrition_changes=[], nutrition_source=None, price_note="サイズにより異なります"))
        self.assertNotIn("<h2>補足</h2>", h)

    def test_nutrition_source_line(self):
        h = g.render_item_page(item())
        self.assertIn("栄養成分の出典：<a", h)
        self.assertLess(h.index("<p class='source'>"), h.index("栄養成分の出典："))
        # 商品の出典リンクと同じURLなら出さない
        h = g.render_item_page(item(nutrition_source={"label": "x", "url": "https://menu.sushiro.example/9001"}))
        self.assertNotIn("栄養成分の出典：", h)

    def test_source_date_format(self):
        self.assertEqual(g.jp_date("2026-10-07"), "2026年10月7日")

    def test_nutrition_notes_are_short(self):
        h = g.render_item_page(item(nutrition_note="公式サイトで公表されているのはカロリー(kcal)のみです"))
        self.assertNotIn("公表されているのは", h)
        self.assertNotIn("転記", h)
        self.assertIn('href="https://nutrition.example', h)  # 栄養の出典は栄養成分の欄に残す
        self.assertIn("アレルギー情報は公式サイトでご確認ください", h)  # アレルゲンの案内は残す
        h = g.render_item_page(item(nutrition_note="ミルクは標準の値です"))
        self.assertIn("ミルクは標準の値です。", h)

    def test_ga4_tag_present_when_set(self):
        from unittest import mock
        with mock.patch.dict(g.CONFIG, {"ga_measurement_id": "G-TEST123"}):
            h = g.render_item_page(item())
        self.assertIn("googletagmanager.com/gtag/js?id=G-TEST123", h)


class TestChainColors(unittest.TestCase):
    def test_css_has_light_and_dark_chain_colors_and_dark_badge_text(self):
        css = g.build_css()
        for c in g.CHAINS:
            self.assertIn(f"--{c['slug']}: {c['color']};", css)
            self.assertIn(f"--{c['slug']}: {c['color_dark']};", css)
            self.assertIn(f'.item[data-chain="{c["slug"]}"] .badge', css)
        self.assertIn("--accent: #1E3A5F", css)
        self.assertIn("prefers-color-scheme: dark", css)
        self.assertIn(".chain-badge { color: #0e1520; }", css)


class TestAdSlots(unittest.TestCase):
    """広告(AdSense)。ヘッダー下1枠＋カード一覧の中(JSが差し込む。最大ADS_MAX_PER_GRID枠)、商品ページはヘッダー下＋本文中の2枠。"""

    def setUp(self):
        from unittest import mock
        p = mock.patch.dict(g.CONFIG, {"adsense_client_id": "ca-pub-1", "adsense_ad_slot": "2"})
        p.start()
        self.addCleanup(p.stop)
        self.items = [item(chain=c, product_id=f"{c}{i}") for c in ("sushiro", "kurasushi", "hamazushi") for i in range(3)]

    def pages(self):
        return {
            "grid": g.render_grid_page("週", "d", self.items, "https://x/"),
            "top": g.render_top(self.items),
            "item": g.render_item_page(self.items[0]),
        }

    def test_real_config_has_both_ad_values(self):
        # 片方だけだと広告が出ない。値は他のポチと共通
        real = json.loads((Path(g.ROOT) / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(real["adsense_client_id"].startswith("ca-pub-"))
        self.assertTrue(real["adsense_ad_slot"])

    def test_head_script_and_vignette_opt_out(self):
        for name, h in self.pages().items():
            self.assertIn("adsbygoogle.js?client=ca-pub-1", h.split("</head>")[0], name)
            self.assertNotIn("<a href", h, name)
            self.assertNotIn("<a class", h, name)

    def test_no_server_side_ad_inside_sortable_grid(self):
        for name, h in self.pages().items():
            for m in re.finditer(r'<div class="grid" data-sortable>(.*?)\n</div>\n', h, re.S):
                self.assertNotIn("ad-slot", m.group(1), name)
                self.assertNotIn("adsbygoogle", m.group(1), name)

    def test_grid_pages_have_ad_js_template_and_constants(self):
        for name in ("grid", "top"):
            h = self.pages()[name]
            self.assertIn("function syncAds()", h, name)
            self.assertIn(f"var AD_EVERY = {g.ADS_EVERY};", h, name)
            self.assertIn(f"var AD_MAX = {g.ADS_MAX_PER_GRID};", h, name)
            self.assertEqual(h.count('<template id="ad-template">'), 1, name)
            self.assertNotIn("__ADS_", h, name)
            self.assertGreater(h.rindex("syncAds();"), h.index("var AD_EVERY"), name)
            # ヘッダー下1枠 + 雛形1つ。実際の差し込み(最大3枠)はJS
            self.assertEqual(h.split("<body>")[1].count('<ins class="adsbygoogle"'), 2, name)
        self.assertEqual((g.ADS_EVERY, g.ADS_MAX_PER_GRID), (12, 3))

    def test_item_page_has_two_ads(self):
        # ヘッダー下(トップと同じ枠)＋本文中の従来枠で2枠。本文中の枠は
        # extras(栄養成分など)がある商品は途中、無い商品は末尾に出る
        h = self.pages()["item"]
        self.assertEqual(h.split("<body>")[1].count('<ins class="adsbygoogle"'), 2)
        self.assertNotIn("<template", h)
        self.assertEqual(h.count("adsbygoogle || []).push"), 1)  # syncAdsの1回だけ(枠ごとのinline pushなし)
        h2 = g.render_item_page(item(nutrition=None, allergens=None, price_history=[]))
        self.assertEqual(h2.split("<body>")[1].count('<ins class="adsbygoogle"'), 2)

    def test_item_page_header_ad_is_same_slot_above_crumbs(self):
        # 商品ページのヘッダー広告はトップと同じ render_ad_slot() の出力で、
        # ヘッダーの直後(パンくずリストより前)に出る
        slot = g.render_ad_slot()
        self.assertTrue(slot)
        for h in (self.pages()["item"], self.pages()["top"]):
            self.assertLess(h.index("</header>"), h.index(slot))
        h = self.pages()["item"]
        self.assertLess(h.index(slot), h.index('<nav class="crumbs">'))

    def test_nothing_when_unset(self):
        from unittest import mock
        with mock.patch.dict(g.CONFIG, {"adsense_client_id": "", "adsense_ad_slot": ""}):
            for name, h in self.pages().items():
                self.assertNotIn("adsbygoogle", h.replace(g.build_css(), ""), name)
                self.assertNotIn("function syncAds", h, name)
                self.assertNotIn("<template", h, name)
                self.assertNotIn('class="ad-slot"', h, name)
                self.assertNotIn("data-google-vignette", h, name)

    def test_one_side_unset_outputs_no_slot(self):
        from unittest import mock
        for key in ("adsense_client_id", "adsense_ad_slot"):
            with mock.patch.dict(g.CONFIG, {key: ""}):
                for name, h in self.pages().items():
                    self.assertNotIn('class="ad-slot"', h, name)

    def test_no_ads_on_empty_pages(self):
        self.assertNotIn('class="ad-slot"', g.render_grid_page("週", "d", [], "https://x/"))

    def test_scripts_are_valid_javascript(self):
        import os, shutil, subprocess, tempfile
        node = shutil.which("node") or "/opt/homebrew/opt/node@22/bin/node"
        if not os.path.exists(node):
            self.skipTest("node がない")
        for m in re.finditer(r"<script>(.*?)</script>", self.pages()["top"], re.S):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
                f.write(m.group(1))
            try:
                r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
            finally:
                os.unlink(f.name)

    def _run_ad_plan(self, cases):
        import json, os, shutil, subprocess
        node = shutil.which("node") or "/opt/homebrew/opt/node@22/bin/node"
        if not os.path.exists(node):
            self.skipTest("node がない")
        script = (
            g.AD_PLAN_JS
            + "\nconsole.log(JSON.stringify(%s.map(function (c) { return computeAdPlan(c, %d, %d); })));"
            % (json.dumps(cases), g.ADS_EVERY, g.ADS_MAX_PER_GRID)
        )
        r = subprocess.run([node, "-e", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_compute_ad_plan(self):
        cases = [[0], [11], [12], [13], [30], [42, 65, 34, 11, 10],
                 [13, 13, 13, 13, 13], [212], [], [13, 5, 20]]
        got = self._run_ad_plan(cases)
        self.assertEqual(got[0], [[]])
        self.assertEqual(got[1], [[]])
        self.assertEqual(got[2], [[]])          # ちょうどAD_EVERY件は置かない
        self.assertEqual(got[3], [[12]])        # 13件: 末尾の1件手前
        self.assertEqual(got[4], [[12, 24]])    # 30件: 36は範囲外
        self.assertEqual(got[5], [[12], [12], [12], [], []])  # 置ける3社に1枠ずつ
        # 13件以上が5社: 等間隔に3社(0,1,3番目)を選び1枠ずつ
        self.assertEqual(got[6], [[12], [12], [], [12], []])
        self.assertEqual(got[7], [[12, 24, 36]])  # 単一グリッドは3枠
        self.assertEqual(got[8], [])
        self.assertEqual(got[9], [[12], [], [12]])
        for plan, counts in zip(got, cases):
            self.assertLessEqual(sum(len(p) for p in plan), g.ADS_MAX_PER_GRID)
            for p, n in zip(plan, counts):
                self.assertEqual(p, sorted(set(p)))
                for i in p:
                    self.assertTrue(0 < i < n)

    def test_place_ads_never_detaches_ad_slots(self):
        # 枠をDOMから外してよいのは「余った枠を捨てる」1か所だけ。並べ替えは.itemしか動かさない
        js = g.SORT_JS
        self.assertEqual(js.count("removeChild("), 1)
        self.assertIn("slots.pop()", js)
        self.assertNotIn("innerHTML", js)
        self.assertIn("el.classList.contains('ad-slot')", js)
        self.assertNotIn("__AD_PLAN__", js)
        self.assertIn("function computeAdPlan", js)


class TestTop(unittest.TestCase):
    def test_website_jsonld(self):
        h = g.render_top([item()])
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', h, re.S)
        ld = json.loads(m.group(1))
        self.assertEqual(ld["@type"], "WebSite")
        self.assertEqual(ld["name"], "回転寿司ポチ")
        self.assertEqual(h.count("application/ld+json"), 1)

    def test_favicon_sizes(self):
        h = g.render_top([item()])
        self.assertIn('<link rel="icon" type="image/png" sizes="96x96" href="/assets/favicon.png">', h)

    def test_favicon_file_is_96px(self):
        import struct
        data = (Path(g.ROOT) / "docs/assets/favicon.png").read_bytes()
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (96, 96))

    def test_groups_by_chain_and_order(self):
        a = item(product_id="1", name="古い", launch_date="2026-09-01")
        b = item(product_id="2", name="新しい", launch_date="2026-10-01")
        c = item(chain="kurasushi", product_id="3", name="くら寿司の", launch_date="2026-09-15")
        h = g.render_top([a, b, c])
        self.assertLess(h.index("新しい"), h.index("古い"))
        self.assertLess(h.index('data-chain="sushiro"'), h.index('data-chain="kurasushi"'))
        self.assertNotIn("社別", h)

    def test_sortable_grid_contains_only_cards(self):
        # 広告設定済みだと全<a>にdata-google-vignetteが付くので、外してから見る
        h = g.render_top([item(), item(product_id="2")]).replace(' data-google-vignette="false"', "")
        for m in re.finditer(r'<div class="grid" data-sortable>\n(.*?)\n</div>\n', h, re.S):
            inner = m.group(1)
            self.assertNotIn("ad-slot", inner)
            self.assertNotIn("<h", inner)
            # 直下の要素は <a class="item"> だけ
            self.assertEqual(len(re.findall(r'<a class="item(?: has-icon)?"', inner)), 2)

    def test_status_filter_default_on_sale_and_ended_hidden_count(self):
        ended = item(product_id="2", status="ended", ended_observed_at="2026-10-06")
        h = g.render_top([item(), ended], today=__import__("datetime").date(2026, 10, 8))
        self.assertIn('<option value="on_sale" selected>', h)
        self.assertIn("販売中の期間限定ネタ (1件)", h)
        self.assertIn("価格は各社公式サイトの表示です（スシローは代表の1店舗・巣本店（大阪府門真市）の価格）", h)

    def test_old_ended_not_on_top(self):
        old = item(product_id="2", status="ended", ended_observed_at="2026-01-01", name="昔のメニュー")
        h = g.render_top([item(), old], today=__import__("datetime").date(2026, 10, 8))
        self.assertNotIn("昔のメニュー", h)

    def test_empty_site_has_no_empty_headings(self):
        h = g.render_top([])
        self.assertNotIn("<h3>", h)

    def test_about_is_short(self):
        h = g.render_top([item()]).replace(' data-google-vignette="false"', "")
        # 運営者の一文（「運営はブログ『ネタフル』のコグレです」）は2026-11-16にフッター・aboutから外した
        self.assertNotIn("運営はブログ", h)
        self.assertIn("非公式サイト", h)
        # 2026-11-23のオーナー指示で、about は目的の1段落だけにした（事実情報・終了判定などの仕様説明は外した）
        self.assertNotIn("記録しているのは事実情報だけ", h)
        self.assertNotIn("説明文と画像は載せていません", h)
        self.assertNotIn("終了の判定は", h)


class TestArchive(unittest.TestCase):
    def test_empty_archive(self):
        h = g.render_archive_index([item()])
        self.assertIn("まだ販売が終わったメニューはありません", h)
        self.assertNotIn("/archive/2026", h)

    def test_months_grouped_by_start_month(self):
        e1 = item(product_id="1", status="ended", ended_observed_at="2026-10-01", launch_date="2026-09-02")
        e2 = item(product_id="2", status="ended", ended_observed_at="2026-10-02", launch_date="2026-09-20")
        e3 = item(product_id="3", status="ended", ended_observed_at="2026-10-03", launch_date="2026-08-18")
        h = g.render_archive_index([e1, e2, e3, item(product_id="4")])
        self.assertIn('/archive/2026-09/', h)
        self.assertIn('/archive/2026-08/', h)
        self.assertLess(h.index("2026-09"), h.index("2026-08"))
        self.assertIn("2026年9月に始まった期間限定ネタ<span class=\"n\">2件", h)

    def test_card_shows_period(self):
        e = item(status="ended", ended_observed_at="2026-10-21")
        self.assertIn("2026-09-02〜2026-10-21", g.render_card(e))
        self.assertIn('data-status="ended"', g.render_card(e))


class TestOutputs(unittest.TestCase):
    def test_robots(self):
        r = g.generate_robots()
        for bot in ["GPTBot", "CCBot", "Google-Extended", "Applebot-Extended", "anthropic-ai", "ClaudeBot",
                    "Bytespider", "meta-externalagent", "cohere-training-data-crawler", "Diffbot", "Omgilibot"]:
            self.assertIn(f"User-agent: {bot}", r)
        self.assertIn("User-agent: *\nAllow: /", r)
        self.assertNotIn("Googlebot", r)
        self.assertIn("Sitemap: https://sushi.netaful.jp/sitemap.xml", r)

    def test_no_rss_and_sitemap(self):
        self.assertFalse(hasattr(g, "generate_rss"))
        sm = g.generate_sitemap([item()], ["2026-09"])
        self.assertIn("https://sushi.netaful.jp/items/sushiro-9001.html", sm)
        self.assertIn("https://sushi.netaful.jp/archive/2026-09/", sm)

    def test_search_index(self):
        idx = g.build_search_index([item(status="ended")])
        self.assertEqual(idx[0]["s"], "ended")
        self.assertEqual(idx[0]["cn"], "スシロー")

    def test_main_generates_and_cleans(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            saved = (g.PRODUCTS, g.DOCS)
            g.PRODUCTS, g.DOCS = tmp / "products", tmp / "docs"
            try:
                (g.PRODUCTS / "sushiro").mkdir(parents=True)
                (g.PRODUCTS / "sushiro/9001.json").write_text(json.dumps(item()), encoding="utf-8")
                ended = item(product_id="9002", status="ended", ended_observed_at="2026-10-01")
                (g.PRODUCTS / "sushiro/9002.json").write_text(json.dumps(ended), encoding="utf-8")
                (g.DOCS / "items").mkdir(parents=True)
                (g.DOCS / "items/sushiro-old.html").write_text("x")
                (g.DOCS / "archive/2025-01").mkdir(parents=True)
                g.main()
                self.assertTrue((g.DOCS / "items/sushiro-9001.html").exists())
                self.assertFalse((g.DOCS / "items/sushiro-old.html").exists())  # 古いページは掃除
                self.assertFalse((g.DOCS / "archive/2025-01").exists())
                self.assertTrue((g.DOCS / "archive/2026-09/index.html").exists())
                self.assertEqual((g.DOCS / "CNAME").read_text().strip(), "sushi.netaful.jp")
                self.assertTrue((g.DOCS / ".nojekyll").exists())
                # くら寿司は0件でも空の見出しだけのページは出さない(「まだ記録がありません」の文だけ)
                tl = (g.DOCS / "chains/kurasushi/index.html").read_text(encoding="utf-8")
                self.assertNotIn('class="chain-group"', tl)
            finally:
                g.PRODUCTS, g.DOCS = saved


class TestLastmod(unittest.TestCase):
    def test_uses_change_dates_not_last_seen(self):
        it = item(first_seen_at="2026-11-03T07:00:00+09:00", last_seen_at="2026-12-05",
                  price_history=[])
        self.assertEqual(g.latest_change_date(it), "2026-11-03")

    def test_picks_latest_of_changes(self):
        it = item(price_history=[{"date": "2026-11-03", "price": 1}, {"date": "2026-11-05", "price": 2}],
                  nutrition_changes=[{"date": "2026-11-06"}], ended_observed_at="2026-11-07", status="ended",
                  relaunches=[{"ended_observed_at": "2026-10-01", "reappeared_at": "2026-11-09"}])
        self.assertEqual(g.latest_change_date(it), "2026-11-09")

    def test_no_date_gives_none(self):
        it = item(first_seen_at=None, price_history=[])
        self.assertIsNone(g.latest_change_date(it))

    def test_sitemap_lastmod(self):
        a = item(product_id="1", price_history=[])
        b = item(product_id="2", status="ended", ended_observed_at="2026-11-06",
                 first_seen_at="2026-10-01T00:00:00+09:00", price_history=[], launch_date="2026-10-01")
        sm = g.generate_sitemap([a, b], ["2026-10"])
        self.assertIn("items/sushiro-1.html</loc><lastmod>2026-11-03</lastmod>", sm)
        self.assertIn("items/sushiro-2.html</loc><lastmod>2026-11-06</lastmod>", sm)
        self.assertIn("https://sushi.netaful.jp/</loc><lastmod>2026-11-06</lastmod>", sm)
        self.assertIn("archive/</loc><lastmod>2026-11-06</lastmod>", sm)
        self.assertIn("archive/2026-10/</loc><lastmod>2026-11-06</lastmod>", sm)
        self.assertIn("chains/sushiro/</loc><lastmod>2026-11-06</lastmod>", sm)
        self.assertIn("chains/kurasushi/</loc></url>", sm)  # 商品が無いチェーンは lastmod なし
        self.assertNotIn(g.datetime.datetime.now(g.JST).date().isoformat(), sm)


class TestUpdatedLabel(unittest.TestCase):
    """トップだけに「最終更新: 2026年10月14日 07:37」(日本時間・電書/家電/林檎ポチと同じ書式)を出す。"""

    def test_label_format_is_jst(self):
        import datetime
        utc = datetime.datetime(2026, 10, 13, 22, 37, tzinfo=datetime.timezone.utc)  # 日本時間 10/14 07:37
        self.assertEqual(g.updated_label(utc.astimezone(g.JST)), "最終更新: 2026年10月14日 07:37")

    def test_top_has_label_but_other_pages_do_not(self):
        top = g.render_top([item()])
        self.assertIn("最終更新: ", top)
        shell = g.page_shell("x", "d", "<p>b</p>", "https://example.invalid/")
        self.assertNotIn("最終更新", shell)  # 全ページに入れると毎日すべてのファイルが変わる


class TestCardLinksAreRootAbsolute(unittest.TestCase):
    """カードのリンクが /items/… になっている(階層のあるページ /chains/x/ などで404にならない)。"""

    def test_card_href_starts_with_slash(self):
        card = g.render_card(item())
        self.assertIn('href="/items/', card)
        self.assertNotIn('href="items/', card)

    def test_grid_page_has_no_relative_item_links(self):
        html = g.render_grid_page("チェーン", "d", [item()], "https://x/")
        self.assertNotIn('href="items/', html)


class TestVisibleBreadcrumbs(unittest.TestCase):
    """見えるパンくず（タイトルの下）。JSON-LD の trail があるページに出す（2026-11-13追加）。"""

    def test_grid_page_with_crumbs_shows_nav_under_title(self):
        trail = [("トップ", "https://sushi.netaful.jp/"),
                 ("スシロー", "https://sushi.netaful.jp/chains/sushiro/")]
        html = g.render_grid_page("スシローの期間限定ネタ", "d", [item()],
                                  "https://sushi.netaful.jp/chains/sushiro/", crumbs=trail)
        nav = ('<nav class="crumbs" aria-label="パンくずリスト"><a data-google-vignette="false" href="/">トップ</a>'
               ' &gt; <span aria-current="page">スシロー</span></nav>')
        self.assertIn(nav, html)
        self.assertLess(html.index('<h1 class="pt">'), html.index(nav))

    def test_grid_page_without_crumbs_has_no_nav(self):
        html = g.render_grid_page("チェーン", "d", [item()], "https://x/")
        self.assertNotIn('aria-label="パンくずリスト"', html)

    def test_archive_index_and_chains_top_show_nav(self):
        self.assertIn('<span aria-current="page">終了した期間限定ネタ</span>',
                      g.render_archive_index([item()]))
        self.assertIn('<span aria-current="page">チェーン一覧</span>', g.render_chains_top())


class TestHeadingStructure(unittest.TestCase):
    """全ページ種別で h1 が1つだけ。トップ以外ではサイト名は h1 でなくページ自身の見出しが h1。
    商品・一覧ページには BreadcrumbList の構造化データが入る。"""

    @staticmethod
    def h1s(html):
        return [re.sub(r"<[^>]+>", "", m).strip() for m in re.findall(r"<h1[^>]*>(.*?)</h1>", html, re.S)]

    @staticmethod
    def breadcrumb(html):
        for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
            d = json.loads(m)
            if d.get("@type") == "BreadcrumbList":
                return [(e["position"], e["name"], e["item"]) for e in d["itemListElement"]]
        return None

    def build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp = Path(tmp.name)
        saved = (g.PRODUCTS, g.DOCS)
        g.PRODUCTS, g.DOCS = tmp / "products", tmp / "docs"
        self.addCleanup(lambda: setattr(g, "PRODUCTS", saved[0]) or setattr(g, "DOCS", saved[1]))
        (g.PRODUCTS / "sushiro").mkdir(parents=True)
        (g.PRODUCTS / "sushiro/9001.json").write_text(json.dumps(item()), encoding="utf-8")
        ended = item(product_id="9002", name="終了ネタ", status="ended", ended_observed_at="2026-10-01")
        (g.PRODUCTS / "sushiro/9002.json").write_text(json.dumps(ended), encoding="utf-8")
        g.main()
        return g.DOCS

    def test_every_page_type_has_exactly_one_correct_h1(self):
        d = self.build()
        read = lambda rel: (d / rel).read_text(encoding="utf-8")
        self.assertEqual(self.h1s(read("index.html")), ["回転寿司ポチ"])
        self.assertEqual(self.h1s(read("archive/index.html")), ["終了した期間限定ネタ (1件)"])
        self.assertEqual(self.h1s(read("archive/2026-09/index.html")),
                         ["2026年9月に始まった期間限定ネタ (1件)"])
        self.assertEqual(self.h1s(read("chains/index.html")), ["チェーン一覧"])
        self.assertEqual(self.h1s(read("chains/sushiro/index.html")), ["スシローの期間限定ネタ (2件・販売中1件)"])
        self.assertEqual(self.h1s(read("chains/kurasushi/index.html")), ["くら寿司の期間限定ネタ"])  # 0件
        self.assertEqual(self.h1s(read("items/sushiro-9001.html")), ["テストラテ"])

    def test_site_name_is_not_a_heading_outside_top(self):
        d = self.build()
        top = (d / "index.html").read_text(encoding="utf-8")
        self.assertRegex(top, r'<h1><a [^>]*href="/">')
        for rel in ["archive/index.html", "chains/index.html", "chains/sushiro/index.html",
                    "items/sushiro-9001.html"]:
            h = (d / rel).read_text(encoding="utf-8")
            self.assertRegex(h, r'<div class="site-name"><a [^>]*href="/">')

    def test_item_sections_are_h2(self):
        h = g.render_item_page(item(price_history=[{"date": "2026-11-03", "price": 600, "price_max": 700},
                                                  {"date": "2026-11-05", "price": 650, "price_max": 700}]))
        self.assertNotIn("<h3", h)
        self.assertNotIn("補足と出典", h)

    def test_breadcrumb_json_ld(self):
        d = self.build()
        base = g.CONFIG.get("site_url", "")
        read = lambda rel: (d / rel).read_text(encoding="utf-8")
        self.assertEqual(self.breadcrumb(read("items/sushiro-9001.html")),
                         [(1, "トップ", base), (2, "スシロー", f"{base}chains/sushiro/"),
                          (3, "テストラテ", f"{base}items/sushiro-9001.html")])
        self.assertEqual(self.breadcrumb(read("chains/sushiro/index.html")),
                         [(1, "トップ", base), (2, "スシロー", f"{base}chains/sushiro/")])
        self.assertEqual(self.breadcrumb(read("chains/kurasushi/index.html"))[-1][1], "くら寿司")
        self.assertEqual(self.breadcrumb(read("chains/index.html")),
                         [(1, "トップ", base), (2, "チェーン一覧", f"{base}chains/")])
        self.assertEqual(self.breadcrumb(read("archive/index.html"))[-1][1], "終了した期間限定ネタ")
        self.assertEqual([n for _, n, _ in self.breadcrumb(read("archive/2026-09/index.html"))],
                         ["トップ", "終了した期間限定ネタ", "2026年9月に始まった期間限定ネタ"])
        self.assertIsNone(self.breadcrumb(read("index.html")))
        self.assertNotIn('"Product"', read("items/sushiro-9001.html"))


class TestCategoryIcon(unittest.TestCase):
    """カードのカテゴリアイコン(2026-11-18追加)。"""

    def test_mapped_category_icon_is_first_child(self):
        card = g.render_card(item(chain="kurasushi", name="テスト商品", category="デザート"))
        self.assertIn('src="/assets/icons/cat/sweets.svg"', card)
        self.assertIn('alt="スイーツ"', card)
        self.assertLess(card.index("cat-icon"), card.index('class="badge"'))

    def test_no_category_uses_guess(self):
        card = g.render_card(item(category=None, name="特選まぐろ握り"))
        self.assertIn("/assets/icons/cat/sushi.svg", card)

    def test_guess_not_shown_as_category(self):
        h = g.render_item_page(item(category=None, name="特選まぐろ握り"))
        self.assertNotIn("カテゴリ：", h)

    def test_guessed_noodles(self):
        card = g.render_card(item(category="サイドメニュー", name="濃厚味噌バターコーンらーめん"))
        self.assertIn("/assets/icons/cat/noodles.svg", card)

    def test_ambiguous_name_still_sushi_on_sushi_site(self):
        # 回転寿司サイトでは、名前で別の種類と分からなければ寿司とみなす(推定の仕様)
        self.assertEqual(g.category_icon(item(category=None, name="ダブルス"))[0], "sushi")

    def test_unguessable_gets_other_icon(self):
        # 推定できない商品も空にせず「その他」を出す（2026-12-17 オーナー決定。新発売ポチと同じ）
        with mock.patch.object(g, "guess_icon", return_value=None):
            card = g.render_card(item(category=None, name="???"))
            self.assertEqual(g.category_icon(item(category=None, name="???")), ("other", "その他"))
        self.assertIn('<img class="cat-icon" src="/assets/icons/cat/other.svg"', card)
        self.assertIn('class="item has-icon"', card)
        self.assertTrue((g.DOCS / "assets" / "icons" / "cat" / "other.svg").is_file())

    def test_every_product_has_icon(self):
        for it in g.load_all_products():
            self.assertIn('class="cat-icon"', g.render_card(it), it["name"])

    def test_item_page_has_larger_icon(self):
        h = g.render_item_page(item(category="にぎり", name="テスト"))
        self.assertIn('width="64"', h)

    def test_every_icon_slug_has_a_file(self):
        slugs = set(g.CATEGORY_ICONS.values()) | set(g.ICON_LABELS)
        for slug in slugs:
            self.assertTrue((g.DOCS / "assets" / "icons" / "cat" / f"{slug}.svg").is_file(), slug)


class TestSearchJsEscapes(unittest.TestCase):
    """検索JSはresults.innerHTMLに入れる値をすべてesc()で包む(商品名の「<」等によるXSS対策)。"""

    JS = g.SEARCH_JS

    def test_esc_defined_with_all_five_entities(self):
        self.assertIn("function esc(v)", self.JS)
        for ent in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
            self.assertIn(ent, self.JS)

    def test_every_field_goes_through_esc(self):
        for field in ("it.c", "it.cn", "it.n", "it.d"):
            self.assertIn("esc(" + field, self.JS)
        self.assertIn("esc(safeUrl(it.u))", self.JS)

    def test_no_raw_field_in_html_concatenation(self):
        # innerHTMLに入れる連結式から esc(...) を除くと、it.xxx が残らないこと
        body = self.JS.split("results.innerHTML = hits.map", 1)[1].split(".join(", 1)[0]
        stripped = re.sub(r"esc\((?:safeUrl\()?it\.\w+[^)]*\)+", "", body)
        for field in ("it.c", "it.cn", "it.n", "it.u", "it.d"):
            self.assertNotRegex(stripped, re.escape(field) + r"\b")


class TestSafeHttpUrl(unittest.TestCase):
    """外部URLは http(s):// のときだけリンクにする（javascript: などは出さない）。"""

    def test_unsafe_scheme_not_linked(self):
        for bad in ("javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1)", "data:text/html,x", "/relative", "//evil.example/x", ""):
            self.assertEqual(g.safe_http_url(bad), "", bad)
            out = g.link_html("ラベル", bad)
            self.assertNotIn("<a ", out, bad)
            self.assertIn("ラベル", out)

    def test_https_linked(self):
        self.assertEqual(g.safe_http_url("https://example.com/a?b=1&c=2"), "https://example.com/a?b=1&c=2")
        out = g.link_html("ラベル", "https://example.com/a?b=1&c=2")
        self.assertIn('<a href="https://example.com/a?b=1&amp;c=2"', out)
        self.assertIn("http://example.com/", g.link_html("x", "http://example.com/"))


if __name__ == "__main__":
    unittest.main()
