#!/usr/bin/env python3
"""株主優待の記録から、公開してよい列だけを items.json に書き出す。

元データは手元のスプレッドシート。そこには株主番号・取得コスト・保有株数・
評価損益・利回りも入っているが、どれも公開しない。株主番号は株主本人を
識別する番号で、取得コストと保有株数は資産構成そのもの。利回りは
優待価値÷取得コストなので、載せると取得単価が逆算できる。

data.json は公開してよい列だけを写したもの。このファイルはそれを読んで確かめ、items.json を書くだけ。
優待価値が空の銘柄は、金額が定まらないもの(オーナーズカードや割引率など)。
優待カテゴリと権利確定月は優待情報サイトで裏を取ったもので、手元の
スプレッドシートとは食い違っていることがある。到着月は実際に届いた月、
優待価値は保有株数しだいなので、どちらも手元の記録をそのまま使う。

直し方は三通り。Mac の管理パネル（http://localhost:8787/db/yutai/）から直すか、
data.json を手で直して python3 build_items.py を走らせるか、GitHub の編集画面で
data.json を直してコミットするか（.github/workflows/build.yml が代わりにビルドする）。
どの場合も、手元で続きを直すときは先に git pull しておく（向こうのコミットが増えているため）。

data.json のキー（slug は証券コード、title は企業名。空の欄は書かない）:
- rows    購入済みの優待。{slug, title, cat, value, cond, fix, arrive, note, page}。
          value は優待価値（円・数字だけ）、cond は条件、fix は権利確定月、arrive は到着月
          （月は「3月,9月」のように , で区切る）、note は中身、page は下の SITE のページ名（必須）。
          memo は、お気に入りの印の無い行のメモ（ページには出ない）。
- picks   お気に入り。{slug: メモ}。特に気に入っているもの。届いたときの手触りが残っているものを選ぶ。
          メモは空でもよい。
- wants   欲しい優待。{slug, title, cat, value, fix, arrive, note, memo, use, sub, page}。
          元データは同じスプレッドシートの「購入候補」シート。向こうにある理論株価と株価差異は
          本人の見立てなので持ってこない。保有株数の欄も、買う規模の話なので出さない。
          arrive は贈呈月。page が空ならリンクの無いカードになる。
          memo は何が嬉しいかの一行で、「何株を目指す」と書いてよい（2026-11-06 に本人が決めた）。
          note（中身）と同じことを言わないよう、店名はどちらか一方に寄せる。
          use と sub は両方書くか両方空にする。金券は暮らしのどこにも効かないので空でもよい。
- others  どのチェックも付いていない銘柄。ページには出ない。
- uses    暮らしのどこで使うか。[{name, en, subs: [{name, slugs}]}]。同じ銘柄は一つの細目にだけ。
          cat が「もらえる物の形」で分けるのに対して、こちらは「生活のどの場面で使うか」で分ける。
          細目の slugs が空の領域は、持っている銘柄がまだ無く、欲しい優待だけがあるもの。
- out     「暮らしのどこで使うか」に出さない銘柄。いまは空。

社名からは「楽しい株主優待＆配当」の銘柄ページへ飛ばす。こちらの保有や取得価格とは関係のない、
誰でも見られる公開ページで、各銘柄の page（向こうのページ名）から組み立てている。
"""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

DATA_KEYS = ["rows", "picks", "wants", "others", "uses", "out"]
ROW_KEYS = ["slug", "title", "cat", "value", "cond", "fix", "arrive", "note", "page"]
WANT_KEYS = ["slug", "title", "cat", "value", "fix", "arrive", "note", "memo", "use", "sub", "page"]
OTHER_KEYS = ["slug", "title", "cat", "value", "cond", "fix", "arrive", "note", "memo", "use", "sub", "page"]

# 社名から飛ばす先。「楽しい株主優待＆配当」(kabuyutai.com) の銘柄ページ。
# 株数別の金額・権利確定日・優待品の写真まで載っていて、いちばん解説が厚い。
# ただし向こうのURLは証券コードではなく社名の綴りなので、コードからは作れない。
# 銘柄を足したら、向こうの該当月の一覧(/yutai/june.html など)でページ名を調べて page に書く。
SITE = "https://www.kabuyutai.com/kobetu/{}.html"

# 優待カテゴリの言葉づかい。ページでは各銘柄のアイコンを選ぶのに使う。
# 以前はこの順でカテゴリ別の節を出していたが、ジャンル別と紛らわしいので節は外した。
# 購入済みで空のものは「その他」として出る。
CAT_ORDER = [
    "食事券・サービス券",
    "自社製品",
    "地場産品",
    "カタログギフト",
    "QUOカード・ギフト券",
    "その他",
]
# 管理パネルで選択肢にする欄。
CHOICES = {"cat": CAT_ORDER}

ASSETS = ["style.css", "app.js"]
MONTHS = [f"{m}月" for m in range(1, 13)]
CODE = re.compile(r"^[0-9][0-9A-Z]{3}$")
PAGE = re.compile(r"^[a-z0-9_-]+$")


class DataError(Exception):
    pass


def fail(msg):
    raise DataError(msg)


def table(data, key, cols):
    """data[key] の各件を、cols の順に全部の欄をそろえた辞書にする。知らない欄は止める。"""
    out = []
    for n, r in enumerate(data[key], 1):
        if not isinstance(r, dict):
            fail(f"{key} の{n}件目が {{…}} の形になっていない")
        extra = sorted(set(r) - set(cols))
        if extra:
            fail(f"{key} の{n}件目に知らない欄がある: {extra}")
        out.append({c: str(r.get(c, "")).strip() for c in cols})
    return out


def load(here):
    data = json.loads((here / "data.json").read_text(encoding="utf-8"))
    for k in DATA_KEYS:
        if k not in data:
            fail(f"data.json に {k} が無い")
    return data


def dump_data(data):
    """1項目1行で書く。GitHub の差分が 1件 = 1行になるように。"""
    j = lambda v: json.dumps(v, ensure_ascii=False)
    parts = []
    for k in DATA_KEYS:
        v = data[k]
        if isinstance(v, list) and v:
            body = ",\n".join("    " + j(x) for x in v)
            parts.append(f"  {j(k)}: [\n{body}\n  ]")
        elif isinstance(v, dict) and v:
            body = ",\n".join(f"    {j(a)}: {j(b)}" for a, b in v.items())
            parts.append(f"  {j(k)}: {{\n{body}\n  }}")
        else:
            parts.append(f"  {j(k)}: {j(v)}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def months(it, key, where):
    ms = [m.strip() for m in it[key].split(",") if m.strip()]
    bad = [m for m in ms if m not in MONTHS]
    if bad:
        fail(f"{where} の月の書き方が不正（「3月,9月」の形）: {it['slug']} の {bad}")
    return ms


def check_common(it, where):
    """どの一覧にも共通の書き方を確かめ、月を一覧にして返す。"""
    if not CODE.match(it["slug"]):
        fail(f"{where} の証券コードは数字か英大文字で4桁: {it['slug']}")
    if not it["title"]:
        fail(f"{where} の企業名が空: {it['slug']}")
    if it["value"] and not it["value"].isdigit():
        fail(f"{where} の優待価値は数字だけ（円）: {it['slug']} の {it['value']}")
    if it["page"] and not PAGE.match(it["page"]):
        fail(f"{where} のページ名は英小文字・数字・ハイフン・下線だけ: {it['slug']} の {it['page']}")
    if it["cat"] and it["cat"] not in CAT_ORDER:
        fail(f"{where} の優待カテゴリが一覧に無い: {it['slug']} の {it['cat']}")
    return {"fix": months(it, "fix", where), "arrive": months(it, "arrive", where)}


def build_payload(data, here):
    rows = table(data, "rows", ROW_KEYS + ["memo"])
    wants = table(data, "wants", WANT_KEYS)
    others = table(data, "others", OTHER_KEYS)
    picks = data["picks"]
    if not isinstance(picks, dict):
        fail("picks は {証券コード: メモ} の形にする")

    seen = []
    for where, lst in (("rows", rows), ("wants", wants), ("others", others)):
        for it in lst:
            check_common(it, where)
            seen.append(it["slug"])
    dup = sorted({c for c in seen if seen.count(c) > 1})
    if dup:
        fail(f"証券コードが重なっている（購入済み・欲しい・どれも無しのどこか一つにだけ置く）: {dup}")

    items = []
    for r in rows:
        mo = check_common(r, "rows")
        if not r["page"]:
            fail(f"リンク先が未登録（page が空）: {r['slug']}")
        it = {"code": r["slug"], "name": r["title"], "cat": r["cat"] or "その他",
              "value": int(r["value"]) if r["value"] else None, "cond": r["cond"],
              "fix": mo["fix"], "arrive": mo["arrive"], "note": r["note"]}
        # お気に入りの印。理由（メモ）は空でもよい。印があれば picks.html に出る。
        if r["slug"] in picks:
            if str(picks[r["slug"]]).strip():
                it["memo"] = str(picks[r["slug"]]).strip()
            it["again"] = True
        it["url"] = SITE.format(r["page"])
        items.append(it)
    by_code = {i["code"]: i for i in items}

    unknown = [c for c in picks if c not in by_code]
    if unknown:
        fail(f"PICKS に一覧外のコードがある: {unknown}")

    uses, placed = [], []
    for u in data["uses"]:
        extra = sorted(set(u) - {"name", "en", "subs"})
        if extra:
            fail(f"uses の「{u.get('name')}」に知らない欄がある: {extra}")
        e = {"name": u["name"], "en": u.get("en", ""), "subs": [], "n": 0}
        for s in u["subs"]:
            e["subs"].append(s["name"])
            e["n"] += len(s["slugs"])
            for c in s["slugs"]:
                if c not in by_code:
                    fail(f"USES に一覧外のコードがある: {c}")
                if c in placed:
                    fail(f"USES で二重に置かれたコードがある: {c}")
                placed.append(c)
                by_code[c]["use"], by_code[c]["sub"] = u["name"], s["name"]
        uses.append(e)
    names = [u["name"] for u in uses]
    if len(set(names)) != len(names) or "" in names:
        fail("領域の名前が空か、重なっている")

    out = [str(c).strip() for c in data["out"]]
    stray = [c for c in out if c not in by_code]
    if stray:
        fail(f"OUT に一覧外のコードがある: {stray}")
    # 新しい銘柄を足したときの入れ忘れを防ぐ。どこかに置くか、出さないと決めるか。
    nowhere = [c for c in by_code if c not in placed and c not in out]
    if nowhere:
        fail(f"USES にも OUT にも無いコードがある: {nowhere}")

    for where, lst in (("wants", wants), ("others", others)):
        for w in lst:
            if w["use"] and w["use"] not in names:
                fail(f"{where} の領域がジャンル別に無い: {w['slug']} の {w['use']}")
            if bool(w["use"]) != bool(w["sub"]):
                fail(f"{where} の領域と細目は両方書くか両方空にする: {w['slug']}")

    out_wants = []
    for w in wants:
        mo = check_common(w, "wants")
        o = {"code": w["slug"], "name": w["title"], "cat": w["cat"],
             "value": int(w["value"]) if w["value"] else None,
             "fix": mo["fix"], "arrive": mo["arrive"], "note": w["note"], "memo": w["memo"]}
        if w["use"]:
            o["use"], o["sub"] = w["use"], w["sub"]
        if w["page"]:
            o["url"] = SITE.format(w["page"])
        out_wants.append(o)

    return {
        "note": "公開してよい列だけを持つ。株主番号・取得コスト・保有株数・評価損益・利回りは入れない。"
                "更新は data.json を直してから python3 build_items.py を実行する（管理パネルからでもよい）。",
        "updated": date.today().isoformat(),
        "uses": uses,
        "months": MONTHS,
        "wants": out_wants,
        "items": items,
    }


def stamp_assets(here):
    """style.css と app.js の URL に中身のハッシュを付ける。

    一度来た人のブラウザには前の app.js が残っている。ページとデータだけ新しくなると
    古いコードが新しい形の items.json を読むことになり、節がまるごと出なくなる。
    中身が変わればURLも変わるようにして、取り違えが起きないようにする。
    """
    tag = hashlib.sha256(b"".join((here / f).read_bytes() for f in ASSETS)).hexdigest()[:8]
    touched = []
    for page in here.glob("*.html"):
        t = u = page.read_text(encoding="utf-8")
        for f in ASSETS:
            u = re.sub(rf'({re.escape(f)})(\?v=[0-9a-f]+)?"', rf'\1?v={tag}"', u)
        if u != t:
            page.write_text(u, encoding="utf-8")
            touched.append(page.name)
    return f"共通ファイルの版を {tag} にした" + (f"（{'・'.join(touched)}）" if touched else "（変更なし）")


def validate(data, here):
    """パネルが保存の前に呼ぶ。空なら通った。"""
    try:
        build_payload(data, here)
    except DataError as e:
        return [str(e)]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return [f"data.json の形が違う: {e!r}"]
    return []


def main():
    here = Path(__file__).resolve().parent
    try:
        data = load(here)
        payload = build_payload(data, here)
    except DataError as e:
        raise SystemExit(str(e))
    (here / "items.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(payload['items'])}件を items.json に書き出した（お気に入り{len(data['picks'])}件・"
          f"欲しい{len(payload['wants'])}件）")
    print(stamp_assets(here))


if __name__ == "__main__":
    main()
