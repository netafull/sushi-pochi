#!/usr/bin/env python3
"""アクセスランキング(直近7日に、このサイトでよく見られたページ)の取得と読み込み。

別サービス(集計係。GA4を読む)が返すJSONを config.json の ranking_url から取得し、
data/access_ranking.json に保存する。サイト生成(generate_site.py)は保存済みの
ファイルだけを読み、ネットワークには行かない。

  GET <ranking_url> ->
    {"version":1,"site":"sushi","generated_at":"2026-12-10T06:00:00+09:00",
     "period":{"start":"2026-12-03","end":"2026-12-09"},
     "items":[{"rank":1,"path":"/items/xxx.html"}, ...]}   (最大20件。表示回数は含まれない)

方針:
- ranking_url が空なら機能オフ。何も表示せず、ネットワークにも行かない。
- 取得に失敗しても、形式が違っても、サイト更新は止めない(常に正常終了)。
  失敗時は保存済みのファイルをそのまま使う。
- site が違う・形式が違うJSONは捨てる(保存もしない)。
- generated_at が14日より古いデータは使わない(保存もしない。読み込み時にも捨てる)。

使い方: python3 scripts/access_ranking.py  (update.yml が generate_site.py の前に実行する)
"""

from __future__ import annotations

import datetime
import json
import os
import re
import tempfile
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
RANKING_PATH = ROOT / "data" / "access_ranking.json"
JST = datetime.timezone(datetime.timedelta(hours=9))

SITE = "sushi"                      # 集計係が返す site の値
DEFAULT_UA = "SushiPochi/1.0 (+https://sushi.netaful.jp/)"
TIMEOUT_SECONDS = 10
MAX_BYTES = 1_000_000
MAX_ITEMS = 20
MAX_AGE = datetime.timedelta(days=14)


def write_json_atomic(path: Path, data, **dumps_kwargs) -> None:
    """同じディレクトリの一時ファイル経由で os.replace する(書き込み途中で落ちても元のファイルを壊さない)。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, **dumps_kwargs))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def normalize_path(path: str) -> str | None:
    """クエリ・フラグメント・末尾スラッシュを落とした、先頭が / のパス。不正なら None。"""
    if not isinstance(path, str):
        return None
    p = urlsplit(path.strip()).path
    if not p.startswith("/"):
        return None
    if len(p) > 1:
        p = p.rstrip("/") or "/"
    return p


def _parse_dt(text) -> datetime.datetime | None:
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt


def _parse_date(text) -> datetime.date | None:
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def validate(data, now: datetime.datetime | None = None, site: str = SITE) -> dict | None:
    """使ってよいデータなら、形を整えた dict を返す。使えないなら None。
    返す dict: {"generated_at": str, "period": {"start","end"}, "items": [{"rank": int, "path": str}, ...]}
    (items は rank 順・パス重複なし・最大20件。表示回数など余分な項目は持たない)"""
    now = now or datetime.datetime.now(JST)
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("site") != site:
        return None
    generated = _parse_dt(data.get("generated_at"))
    if generated is None or now - generated > MAX_AGE:
        return None
    period = data.get("period")
    if not isinstance(period, dict):
        return None
    start, end = _parse_date(period.get("start")), _parse_date(period.get("end"))
    if start is None or end is None or start > end:
        return None
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        return None
    rows = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        rank, path = it.get("rank"), normalize_path(it.get("path"))
        if isinstance(rank, bool) or not isinstance(rank, int) or path is None:
            continue
        rows.append((rank, path))
    rows.sort(key=lambda r: r[0])
    items, seen = [], set()
    for rank, path in rows:
        if path in seen:
            continue
        seen.add(path)
        items.append({"rank": rank, "path": path})
        if len(items) >= MAX_ITEMS:
            break
    return {
        "generated_at": data["generated_at"],
        "period": {"start": period["start"], "end": period["end"]},
        "items": items,
    }


def load_saved(path: Path = RANKING_PATH, now: datetime.datetime | None = None) -> dict | None:
    """保存済みのランキングを読む。無い・壊れている・古い・site違いなら None(例外は出さない)。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return validate(data, now)


def match_items(ranking: dict | None, valid_paths: dict[str, dict], limit: int = MAX_ITEMS) -> list[tuple[int, dict]]:
    """ランキングのパスを、このサイトに実在する個別ページ(valid_paths: パス -> 商品)と突き合わせる。
    実在しないパスは落とし、順位は詰め直して 1 から振る。[(順位, 商品), ...]"""
    if not ranking:
        return []
    out = []
    for row in ranking["items"]:
        item = valid_paths.get(row["path"])
        if item is None:
            continue
        out.append((len(out) + 1, item))
        if len(out) >= limit:
            break
    return out


def period_label(ranking: dict) -> str:
    """「12月3日〜12月9日」"""
    s = datetime.date.fromisoformat(ranking["period"]["start"])
    e = datetime.date.fromisoformat(ranking["period"]["end"])
    return f"{s.month}月{s.day}日〜{e.month}月{e.day}日"


def fetch(url: str, ua: str = DEFAULT_UA, timeout: int = TIMEOUT_SECONDS):
    """JSONを1回だけGETして返す。失敗したら例外。"""
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        body = res.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("response too large")
    return json.loads(body.decode("utf-8"))


def update(config: dict, path: Path = RANKING_PATH, now: datetime.datetime | None = None, fetcher=fetch) -> str:
    """ランキングを取得して保存する。結果を表す短いメッセージを返す。例外は出さない。"""
    url = (config.get("ranking_url") or "").strip()
    if not url:
        return "ranking_url が空のため何もしません(機能オフ)"
    try:
        data = fetcher(url, config.get("user_agent") or DEFAULT_UA)
    except Exception as e:  # ネットワーク・HTTP・JSON解析の失敗はすべて「保存済みを使う」に倒す
        return f"取得に失敗したため保存済みのデータを使います: {type(e).__name__}: {e}"
    ranking = validate(data, now)
    if ranking is None:
        return "取得したJSONが使えない(形式・site・日付が不正、または古い)ため保存しません"
    try:
        # generate_site.py が読む値だけを保存する(version/site を付けて validate を通る形のまま)
        write_json_atomic(
            Path(path),
            {"version": 1, "site": SITE, **ranking},
            ensure_ascii=False, indent=2,
        )
    except Exception as e:
        return f"保存に失敗したため保存済みのデータを使います: {type(e).__name__}: {e}"
    return f"ランキングを保存しました({len(ranking['items'])}件)"


def main() -> int:
    try:
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        print(update(config))
    except Exception as e:  # 何があってもサイト更新は止めない
        print(f"アクセスランキングの取得でエラー(無視して続行): {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
