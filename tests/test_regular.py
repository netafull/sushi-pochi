"""定番メニューの記録と表示(2026-12-20から)のテスト。合成フィクスチャだけを使い、本物の data/ docs/ には書かない。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from helpers import FakeSite, TempData, run_chain, prod
import crawl
import generate_site as g
import parsers as P
import synth as S


def uobei_site(products):
    return FakeSite({S.UOBEI_MENU_API: S.uobei_menu_json(products)})


def fair(tid, name="テストフェア"):
    return S.uobei_product(tid, name, start="2026-12-01", end="2026-12-31")


def reg(tid, name=None, cat="握り", price=110):
    return S.uobei_product(tid, name or f"定番{tid}", price=price, cat=cat, start="2020-01-01", end="2099-12-31")


def kinds(chain):
    return {p["product_id"]: (p["limited_kind"], p["status"]) for p in crawl.load_chain_products(chain)}


class TestRegularCap(unittest.TestCase):
    def test_new_regulars_are_capped_per_run_and_spread_over_days(self):
        products = [fair(1), fair(2)] + [reg(100 + i) for i in range(30)]
        with TempData(), mock.patch.dict(crawl.CONFIG, {"regular_max_new_per_run": 20}):
            _, st = run_chain(crawl.crawl_uobei, uobei_site(products), "2026-12-20")
            s = st["uobei"]
            self.assertEqual(s["new_products"], 2)
            self.assertEqual(s["regular_created"], 18)  # 上限20から、その回の新規の限定2件を引いた分
            self.assertEqual(s["regular_deferred"], 12)
            self.assertTrue(s["list_ok"])
            _, st = run_chain(crawl.crawl_uobei, uobei_site(products), "2026-12-21")
            self.assertEqual(st["uobei"]["regular_created"], 12)
            self.assertNotIn("regular_deferred", st["uobei"])
            self.assertEqual(len(crawl.load_chain_products("uobei")), 32)

    def test_regulars_do_not_trip_the_burst_guard(self):
        # baseline ができた後に定番が大量に載っても、歯止め(構造変更の疑い)は働かない
        with TempData():
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2)]), "2026-12-19")
            products = [fair(1), fair(2)] + [reg(100 + i) for i in range(200)]
            pending, st = run_chain(crawl.crawl_uobei, uobei_site(products), "2026-12-20")
            self.assertTrue(st["uobei"]["list_ok"])
            self.assertNotIn(crawl.BURST_KEY, pending.get("uobei", {}))
            self.assertEqual(st["uobei"]["regular_created"], 20)

    def test_record_regular_false_stops_new_regulars(self):
        with TempData(), mock.patch.dict(crawl.CONFIG, {"record_regular": False}):
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), reg(100)]), "2026-12-20")
            self.assertEqual(kinds("uobei"), {"1": ("フェア商品", "on_sale")})


class TestSwitch(unittest.TestCase):
    def test_fair_to_regular_and_back(self):
        with TempData():
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2)]), "2026-12-19")
            # 1 がフェアの扱いから外れて通常のカテゴリに残った
            run_chain(crawl.crawl_uobei, uobei_site([reg(1, "テストフェア"), fair(2)]), "2026-12-20")
            p = prod("uobei", "1")
            self.assertEqual((p["limited_kind"], p["status"], p["regular_since"]), ("定番", "on_sale", "2026-12-20"))
            self.assertIsNone(p["planned_end_text"])
            # またフェアとして載ったら限定に戻す
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2)]), "2026-12-21")
            p = prod("uobei", "1")
            self.assertEqual(p["limited_kind"], "フェア商品")
            self.assertNotIn("regular_since", p)

    def test_too_many_switches_at_once_are_held(self):
        with TempData(), mock.patch.dict(crawl.CONFIG, {"regular_switch_max_per_run": 2}):
            run_chain(crawl.crawl_uobei, uobei_site([fair(i) for i in range(1, 6)]), "2026-12-19")
            _, st = run_chain(crawl.crawl_uobei, uobei_site([fair(1)] + [reg(i) for i in range(2, 6)]), "2026-12-20")
            self.assertEqual(st["uobei"]["regular_switch_held"], 4)
            for i in range(2, 6):
                p = prod("uobei", str(i))
                self.assertEqual((p["limited_kind"], p["status"], p["last_seen_at"]),
                                 ("フェア商品", "on_sale", "2026-12-20"))


class TestSeasonalInRegularCategory(unittest.TestCase):
    def kappa_site(self, products, regular_codes):
        return FakeSite({S.KAPPA_MENU_JSON: S.kappa_menu_json(products),
                         S.KAPPA_CAT_JSON: S.kappa_cat_json(["1"], regular_codes)})

    def test_near_close_date_items_are_not_regular(self):
        products = [S.kappa_product("1", "限定ネタ", release="2026-12-01 00:00:00", close="2026-12-31 21:00:00"),
                    S.kappa_product("2", "定番まぐろ", release="2020-01-01 00:00:00", close="2028-01-12 21:00:00"),
                    S.kappa_product("3", "冬の寒ぶり", release="2026-11-26 00:00:00", close="2027-03-10 21:00:00")]
        with TempData():
            _, st = run_chain(crawl.crawl_kappasushi, self.kappa_site(products, ["2", "3"]), "2026-12-20")
            self.assertEqual(kinds("kappasushi"), {"1": ("期間限定ネタ", "on_sale"), "2": ("定番", "on_sale")})
            self.assertEqual(st["kappasushi"]["regular_seasonal_skipped"], 1)
            # 記録済みの定番に近い終了日が付いても追跡を続け、終了日を過ぎたら終了にする
            products[1] = S.kappa_product("2", "定番まぐろ", release="2020-01-01 00:00:00", close="2027-01-05 21:00:00")
            run_chain(crawl.crawl_kappasushi, self.kappa_site(products, ["2", "3"]), "2026-12-21")
            self.assertEqual(prod("kappasushi", "2")["status"], "on_sale")
            run_chain(crawl.crawl_kappasushi, self.kappa_site(products, ["2", "3"]), "2027-01-06")
            self.assertEqual(prod("kappasushi", "2")["status"], "ended")


class TestEndGuard(unittest.TestCase):
    def test_regulars_end_after_two_misses(self):
        with TempData():
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), reg(100), reg(101)]), "2026-12-19")
            for d in ("2026-12-20", "2026-12-21"):
                run_chain(crawl.crawl_uobei, uobei_site([fair(1), reg(100)]), d)
            self.assertEqual(prod("uobei", "101")["status"], "ended")
            self.assertEqual(prod("uobei", "100")["status"], "on_sale")

    def test_no_end_judgement_when_a_whole_category_vanishes(self):
        with TempData():
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2), reg(100), reg(200, cat="デザート")]),
                      "2026-12-19")
            for d in ("2026-12-20", "2026-12-21"):
                _, st = run_chain(crawl.crawl_uobei, uobei_site([fair(1), reg(100)]), d)
                self.assertFalse(st["uobei"]["list_ok"])
            self.assertEqual(prod("uobei", "200")["status"], "on_sale")
            self.assertEqual(prod("uobei", "2")["status"], "on_sale")  # この回は限定の終了判定もしない

    def test_regulars_protected_when_none_could_be_read(self):
        with TempData():
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2), reg(100)]), "2026-12-19")
            for d in ("2026-12-20", "2026-12-21"):
                run_chain(crawl.crawl_uobei, uobei_site([fair(1)]), d)
            self.assertEqual(prod("uobei", "100")["status"], "on_sale")
            self.assertEqual(prod("uobei", "2")["status"], "ended")  # 限定の終了判定は続ける

    def test_list_state_counts_limited_only(self):
        with TempData() as base:
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), fair(2), reg(100), reg(101)]), "2026-12-19")
            state = json.loads((base / "list_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["uobei"]["count"], 2)


class TestParsers(unittest.TestCase):
    def test_sushiro_regulars_come_from_tabs(self):
        tabs = [
            ("フェア商品", [S.sushiro_item("1", "フェアの品", annotation=S.period_ann()),
                         S.sushiro_item("2", "おすすめ掲載の通常品")]),
            ("にぎり", [S.sushiro_item("3", "まぐろ", 120, "40kcal"),
                      S.sushiro_item("4", "えび", annotation="※お持ち帰り対象外。")]),
            ("ランチ", [S.sushiro_item("5", "平日ランチ")]),
            ("お持ち帰りメニュー", [S.sushiro_item("6", "持ち帰りセット")]),
        ]
        import datetime
        r = P.parse_sushiro_menu(S.sushiro_tabbed_page(tabs), datetime.date(2026, 11, 3))
        self.assertEqual([i["id"] for i in r["items"]], ["1"])
        self.assertEqual([(i["id"], i["category"], i["price"], i["kcal"], i["takeout_ng"]) for i in r["regular"]],
                         [("3", "にぎり", 120, 40.0, False), ("4", "にぎり", 110, 38.0, True)])

    def test_sushiro_without_tabs_returns_no_regulars(self):
        import datetime
        r = P.parse_sushiro_menu(S.sushiro_page([S.sushiro_item("3", "まぐろ")]), datetime.date(2026, 11, 3))
        self.assertEqual(r["regular"], [])

    def test_kura_lunch_is_marked(self):
        h = S.kura_page([("ランチ", [S.kura_item("1", "ランチ 天丼【平日11時～15時限定】"),
                                    S.kura_item("2", "まぐろ")])])
        r = P.parse_kura_menu(h)
        self.assertEqual([(i["id"], i["lunch"]) for i in r["items"]], [("1", True), ("2", False)])

    def test_kappa_regulars_skip_takeout_and_limited(self):
        menu = S.kappa_menu_json([S.kappa_product("1", "限定ネタ"), S.kappa_product("2", "定番まぐろ"),
                                  S.kappa_product("3", "持ち帰りセット")])
        cats = json.dumps({"BrandCategory": [
            {"category_id": "6", "category_name": "期間限定ネタ", "product_lists": ["1"]},
            {"category_id": "5", "category_name": "定番にぎり", "product_lists": ["1", "2"]},
            {"category_id": "9", "category_name": "お持ち帰り：セット", "product_lists": ["3"]},
        ]}, ensure_ascii=False)
        r = P.parse_kappa(menu, cats)
        self.assertEqual([(i["code"], i["category"]) for i in r["regular"]], [("2", "定番にぎり")])

    def test_uobei_near_end_date_is_still_regular(self):
        # 魚べいは通常の品にも全部、メニュー改定までの終了日が入っている(2026-12-24確認)
        def item(end):
            return S.uobei_product(100, "テストまぐろ", cat="握り", start="2026-04-01", end=end)
        with TempData():
            _, st = run_chain(crawl.crawl_uobei, uobei_site([fair(1), item("2027-03-31")]), "2026-12-24")
            self.assertEqual(st["uobei"]["regular_created"], 1)
            p = prod("uobei", "100")
            self.assertEqual((p["limited_kind"], p["status"]), ("定番", "on_sale"))
            self.assertIsNone(p.get("planned_end_text"))
            # 終了日が延びれば販売中のまま、延びなければ終了日を過ぎた回に終わる
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), item("2027-09-30")]), "2027-04-01")
            self.assertEqual(prod("uobei", "100")["status"], "on_sale")
            run_chain(crawl.crawl_uobei, uobei_site([fair(1), item("2027-09-30")]), "2027-10-01")
            self.assertEqual(prod("uobei", "100")["status"], "ended")

    def test_uobei_skips_lunch_by_name(self):
        r = P.parse_uobei_menu(S.uobei_menu_json([reg(1, "ランチ醤油ラーメン", cat="サイドメニュー"), reg(2),
                                                   reg(3, "平日限定 味玉ラーメン", cat="サイドメニュー")]))
        self.assertEqual([x["id"] for x in r["regular"]], ["2"])

    def test_uobei_skips_takeout_categories(self):
        r = P.parse_uobei_menu(S.uobei_menu_json([reg(1), reg(2, cat="お持ち帰り商品"), reg(3, cat="")]))
        self.assertEqual([i["id"] for i in r["regular"]], ["1"])


def item(**kw):
    base = {
        "chain": "kurasushi", "product_id": "100", "name": "定番まぐろ", "category": "にぎり",
        "price": 115, "price_max": None, "price_note": None, "launch_date": None, "planned_end_text": None,
        "nutrition": {"kcal": 80.0}, "limited_kind": "定番", "official_url": "https://www.kurasushi.co.jp/menu/",
        "first_seen_at": "2026-12-20T07:00:00+09:00", "last_seen_at": "2026-12-20",
        "status": "on_sale", "ended_observed_at": None,
        "price_history": [{"date": "2026-12-20", "price": 115, "price_max": None}],
    }
    base.update(kw)
    return base


class TestDisplay(unittest.TestCase):
    def build(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp = Path(tmp.name)
        saved = (g.PRODUCTS, g.DOCS)
        g.PRODUCTS, g.DOCS = tmp / "products", tmp / "docs"
        self.addCleanup(lambda: setattr(g, "PRODUCTS", saved[0]) or setattr(g, "DOCS", saved[1]))
        (g.PRODUCTS / "kurasushi").mkdir(parents=True)
        recs = [item(),
                item(product_id="101", name="定番プリン", category="デザート"),
                item(product_id="102", name="元フェア品", launch_date="2026-11-01", regular_since="2026-12-20",
                     limited_kind_before_regular="フェア商品"),
                item(product_id="200", name="テストフェア", category="にぎり", limited_kind="フェア商品",
                     launch_date="2026-12-01")]
        for r in recs:
            (g.PRODUCTS / "kurasushi" / f"{r['product_id']}.json").write_text(json.dumps(r), encoding="utf-8")
        g.main()
        return g.DOCS

    def test_regulars_only_on_chain_page_item_pages_search_and_sitemap(self):
        d = self.build()
        read = lambda rel: (d / rel).read_text(encoding="utf-8")
        top = read("index.html")
        self.assertIn("テストフェア", top)
        self.assertNotIn("定番まぐろ", top)
        chain = read("chains/kurasushi/index.html")
        self.assertIn("定番メニュー（3品）", chain)
        self.assertIn("にぎり（2品）", chain)
        self.assertIn("デザート（1品）", chain)
        self.assertLess(chain.index("テストフェア"), chain.index('id="regular"'))
        self.assertIn("(1件・販売中1件)", chain)  # 見出しの件数は期間限定だけ
        self.assertTrue((d / "items/kurasushi-100.html").exists())
        self.assertIn("kurasushi-100.html", read("sitemap.xml"))
        self.assertIn("定番まぐろ", read("search-index.json"))
        self.assertNotIn("定番まぐろ", read("archive/index.html"))

    def test_regular_item_page(self):
        h = g.render_item_page(item(product_id="102", name="元フェア品", launch_date="2026-11-01"))
        self.assertIn("2026-12-20（記録開始日）〜 販売中", h)  # フェアの開始日を発売日のように出さない
        self.assertIn("定番メニューとして記録しています", h)
        self.assertNotIn("公式発表が見当たりません", h)
        self.assertIn("<span>定番</span>", h)

    def test_regular_section_empty(self):
        self.assertEqual(g.render_regular_section({"slug": "x"}, []), "")


if __name__ == "__main__":
    unittest.main()
