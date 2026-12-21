# 紹介文を定番の記録に合わせる（2026-12-21）

オーナー承認：2026-12-21「紹介文はその案で進めて」。案の正本は teiban-impl-report.md の「文案変更案」。
**マージ・デプロイはしていない。**

## 何を変えたか
- config.json
  - top_title：回転寿司ポチ｜期間限定ネタと定番のカロリー・価格アーカイブ
  - site_tagline：…魚べいの期間限定ネタと定番メニューを記録して残す
  - site_description：…期間限定ネタ・フェア商品と定番メニューを毎日記録し、…（以降は現行どおり）
  - about：「期間限定ネタとフェア商品、定番メニューを記録しています。」に変え、末尾に「定番メニューは、記録を始めた日から、価格が変わった日を残しています。」を追加
- tests/test_engine.py：top_title を確かめるテストの期待値を新しい文言に合わせた
- docs/：generate_site.py で作り直した（434ファイル）

## docs の差分について
- 新しい紹介文（全ページのフッター、トップの title・og・description・about）
- 既にマージ済みの定番対応（#24）の表示で、まだ docs に出ていなかったもの：
  - 全ページのインラインCSSに入る `.regular-menu` のスタイル
  - チェーン一覧ページの meta description「〜と定番メニューの一覧」
- data/ は変えていない。

## どう検証したか
- テスト：311件すべて成功（`cd tests && python3 -m unittest discover -s . -p 'test_*.py'`）
- 古い文言が config.json・scripts・tests・README に残っていないことを grep で確認した

## やらなかったこと
- URL・canonical・広告・巡回の処理には触れていない
