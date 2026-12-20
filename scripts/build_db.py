#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""厚労省 介護サービス情報公表システムのオープンデータ CSV から、画面が読む SQLite を作る（17種別）。

  /usr/bin/python3 scripts/build_db.py
  → php/kkaigo_data/kkaigo.sqlite

入力は scripts/fetch_kaigo.py が /mnt/data/kkaigo/raw に落とした CSV。扱うのは次の17種別（2026-09-24 に4→17）。
  訪問・ケアマネ … 訪問介護（110）・居宅介護支援（430＝ケアマネ事業所）・夜間対応型訪問介護（710）・
                   定期巡回・随時対応型訪問介護看護（760）
  入所 … 特別養護老人ホーム（510）・介護老人保健施設（520）・地域密着型特別養護老人ホーム（540）・
          認知症対応型共同生活介護（320）・特定施設の有料老人ホーム（331）／軽費老人ホーム（332）／
          サービス付き高齢者向け住宅（334）
  通所 … 通所介護（150）・通所リハビリテーション（160）・地域密着型通所介護（780）・認知症対応型通所介護（720）
  短期入所 … 短期入所生活介護（210）・短期入所療養介護（老健・220）
訪問看護は別製品 khokan の領域なので入れない。

**時点が2つしか無い**（2024年12月末＝ファイル日付20250106、2026年6月末＝20260709）。
だから「消えた」は、この1区間（1年半）の話。画面では期間を必ず書く。

**定員は入所・通所・短期入所の種別だけ読む**（CAP_CODES）。訪問系・ケアマネは定員という考え方が無く、
CSV の「定員」列には 0 や日付のような値（20241225 など）が入っているので読まない（None）。
入所・通所系でも **約半数は定員が空欄か 0**（公表データに入っていない）。0・空欄は None にし、
日付の混入など明らかに定員でない値（1,000以上）も None にする。地域密着型は制度上の上限
（地域密着型通所介護 18人以下・地域密着型特養 29人以下）を超える値を None にする
（地域密着型通所介護は約14%が18人超＝延べ人数などが入っている）。

法人は **法人番号ではなく正規化した法人名** で束ねる（番号の空欄・ゆれがある）。

テーブルは4つ（同じ型の他のナビ製品と同じ形）。
  offices … 最新時点の全事業所。緯度経度つき。
  counts  … 時点 × 種別 × 市区町村 の公表件数。
  gone    … 前の時点に載っていて最新には載っていない事業所番号（法人つき・最後の定員つき）。
  meta    … 時点・出典・トップページ用の集計。

**増減の言い方に気をつける。**公表件数は「公表された件数」であって事業所数ではない。
消えた理由は公表されていないので「廃止」とは書かない（休止・法人再編での番号付け替えも「消えた」に入る）。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = Path(os.environ.get("KKAIGO_RAW_DIR", "/mnt/data/kkaigo/raw"))
OUT_DIR = ROOT / "php" / "kkaigo_data"
OUT = OUT_DIR / "kkaigo.sqlite"
# 掲載の削除を頼まれた法人（data/takedown.json）。法人番号か事業所番号が当たれば offices・gone に入れない。
_TD = json.loads((ROOT / "data" / "takedown.json").read_text(encoding="utf-8")) if (ROOT / "data" / "takedown.json").exists() else {"corps": []}
TAKEDOWN_CORP_NOS = {c["corp_no"] for c in _TD["corps"] if c.get("corp_no")}
TAKEDOWN_OFFICE_NOS = {no for c in _TD["corps"] for no in c.get("office_nos", [])}


def taken_down(r: dict) -> bool:
    return r["法人番号"].strip() in TAKEDOWN_CORP_NOS or r["事業所番号"].strip() in TAKEDOWN_OFFICE_NOS
KINDS = {
    "110": "訪問介護", "430": "居宅介護支援",
    "760": "定期巡回・随時対応型訪問介護看護", "710": "夜間対応型訪問介護",
    "510": "特別養護老人ホーム", "520": "介護老人保健施設",
    "540": "地域密着型特別養護老人ホーム", "320": "認知症対応型共同生活介護（グループホーム）",
    "331": "有料老人ホーム（特定施設）", "332": "軽費老人ホーム（特定施設）",
    "334": "サービス付き高齢者向け住宅（特定施設）",
    "150": "通所介護（デイサービス）", "160": "通所リハビリテーション",
    "780": "地域密着型通所介護", "720": "認知症対応型通所介護",
    "210": "短期入所生活介護（ショートステイ）", "220": "短期入所療養介護（老健）",
}
# **表示名は検索されている言い方に寄せる。** 510 は制度上「介護老人福祉施設」だが、
# 住民は「特別養護老人ホーム」で検索する（横浜市 特別養護老人ホーム 390／介護老人福祉施設は実測0）。
# 定員を読む種別（入所・通所・短期入所）。訪問系・ケアマネ（110/430/710/760）は読まない。
CAP_CODES = {"510", "520", "540", "320", "331", "332", "334", "150", "160", "780", "720", "210", "220"}
# 制度上の上限がある種別。超えた値は定員ではない（延べ人数などの混入）ので読まない。
CAP_LIMIT = {"780": 18, "540": 29}
SRC_URL = "https://www.mhlw.go.jp/stf/kaigo-kouhyou_opendata.html"
ATTRIBUTION = "出典: 介護サービス情報公表システム（厚生労働省）のオープンデータを加工して作成"

STRIP = re.compile(
    r"訪問介護事業所|訪問介護ステーション|訪問介護|居宅介護支援事業所|居宅介護支援センター|居宅介護支援"
    r"|ケアプランセンター|ケアマネジメントセンター|ケアマネセンター|ケアセンター|ヘルパーステーション|ヘルパー"
    r"|指定居宅介護支援|介護サービス|事業所|ステーション|センター|株式会社|合同会社|有限会社|合資会社"
    r"|社会福祉法人|医療法人社団|医療法人財団|医療法人|一般社団法人|一般財団法人|公益社団法人|公益財団法人"
    r"|特定非営利活動法人|ＮＰＯ法人|NPO法人|生活協同組合|農業協同組合|社会福祉協議会")
PUNCT = re.compile(r"[\s　・（）()「」『』\[\]【】〔〕\-－‐–—~〜～/／,，.．]")

PREFS = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 "
         "神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 "
         "大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 "
         "福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split()


def read_csv(path: Path) -> list[dict]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("utf-8", "replace")
    return list(csv.DictReader(io.StringIO(text)))


def name_core(name: str) -> str:
    return PUNCT.sub("", STRIP.sub("", name)).strip()


def corp_key(corp: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", corp or ""))


def city_key(city: str) -> str:
    """政令市・東京23区をまたいで数えるためのキー。札幌市中央区 → 札幌市。"""
    m = re.match(r"^(.+?市)(.+区)$", city)
    return m.group(1) if m else city


def timepoints() -> list[str]:
    return sorted(d.name for d in RAW.iterdir() if d.is_dir() and re.fullmatch(r"\d{8}", d.name))


def tp_label(d: str) -> str:
    """ファイル日付 → 時点の呼び方。20250106→2024年12月末、20260709→2026年6月末（提供時期は毎年6月末・12月末）。"""
    y, m = int(d[:4]), int(d[4:6])
    if m <= 3:
        return f"{y - 1}年12月末"
    if m <= 9:
        return f"{y}年6月末"
    return f"{y}年12月末"


def schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    DROP TABLE IF EXISTS offices;
    CREATE TABLE offices (
      id INTEGER PRIMARY KEY,
      kind TEXT NOT NULL,
      office_no TEXT, name TEXT NOT NULL, name_kana TEXT, name_core TEXT,
      corp TEXT, corp_no TEXT, corp_key TEXT,
      pref TEXT, city TEXT, city_key TEXT, addr TEXT, addr2 TEXT,
      tel TEXT, fax TEXT, url TEXT,
      lat REAL, lon REAL,
      capacity INTEGER,
      days TEXT, note TEXT, kyosei TEXT, remarks TEXT, area_code TEXT);
    CREATE INDEX offices_city ON offices(pref, city_key);
    CREATE INDEX offices_kind ON offices(kind);
    CREATE INDEX offices_core ON offices(name_core);
    CREATE INDEX offices_geo ON offices(lat, lon);
    CREATE INDEX offices_corp ON offices(corp_key);

    DROP TABLE IF EXISTS counts;
    CREATE TABLE counts (tp TEXT NOT NULL, kind TEXT NOT NULL, pref TEXT, city_key TEXT, n INTEGER NOT NULL);
    CREATE INDEX counts_city ON counts(pref, city_key, kind, tp);
    CREATE INDEX counts_tp ON counts(tp, kind);

    DROP TABLE IF EXISTS gone;
    CREATE TABLE gone (
      kind TEXT NOT NULL, office_no TEXT, name TEXT,
      pref TEXT, city TEXT, city_key TEXT,
      corp TEXT, corp_no TEXT, corp_key TEXT,
      capacity INTEGER, last_tp TEXT NOT NULL);
    CREATE INDEX gone_city ON gone(pref, city_key);
    CREATE INDEX gone_tp ON gone(last_tp);
    CREATE INDEX gone_corp ON gone(corp_key);

    DROP TABLE IF EXISTS meta;
    CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
    """)


def to_int(s: str):
    s = (s or "").strip()
    return int(s) if s.isdigit() else None


def capacity(code: str, r: dict):
    """定員。入所・通所・短期入所だけ。0・空欄・明らかに定員でない値は None（公表データに定員が無い）。"""
    if code not in CAP_CODES:
        return None
    v = to_int(r.get("定員", ""))
    if not v or v >= 1000 or v > CAP_LIMIT.get(code, 999):
        return None
    return v



# 携帯電話の番号（070・080・090）は載せない（2026-12-01）。
# 公表データには事業所の電話として個人の携帯が入っていることがあり、元役員の個人の番号に
# 問い合わせの電話がかかっているという申し出があった。電話・FAX の欄は番号ごと消し、
# 住所・備考に書き込まれた番号はその部分だけ消す。全角数字・かっこ区切りも拾う。0800（フリーダイヤル）は携帯ではないので消さない。
MOBILE_RE = re.compile(r"(?<!\d)[0０][789７８９][0０]\D{0,2}[1-9１-９]\d{3}\D{0,2}\d{4}(?!\d)")
MOBILE_NOTE = "（携帯番号は掲載していません）"


def scrub_mobile(db) -> int:
    n = 0
    rows = db.execute("SELECT rowid, tel, fax, addr, addr2, note FROM offices").fetchall()
    for row in rows:
        rowid, vals = row[0], list(row[1:])
        new = []
        for i, v in enumerate(vals):
            if not isinstance(v, str) or not MOBILE_RE.search(v):
                new.append(v); continue
            if i < 2:
                v = MOBILE_RE.sub("", v).strip(" 　/／,、・")
            elif ['addr', 'addr2', 'note'][i - 2].startswith("addr"):
                v = MOBILE_RE.sub("", v).strip()
            else:
                v = MOBILE_RE.sub(MOBILE_NOTE, v)
                v = re.sub(r"[（(]\s*" + re.escape(MOBILE_NOTE) + r"\s*[）)]", MOBILE_NOTE, v)  # かっこの二重を防ぐ
            new.append(v)
        if new != vals:
            db.execute("UPDATE offices SET tel=?, fax=?, addr=?, addr2=?, note=? WHERE rowid=?", (*new, rowid))
            n += 1
    return n


def main() -> int:
    tps = timepoints()
    if not tps:
        print(f"生データが無い。先に fetch_kaigo.py を実行する（{RAW}）", file=sys.stderr)
        return 2
    latest = tps[-1]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    conn = sqlite3.connect(OUT)
    schema(conn)

    n_off = 0
    for code, kind in KINDS.items():
        p = RAW / latest / f"{code}.csv"
        if not p.exists():
            print(f"  ! {kind}: {p} が無い", file=sys.stderr)
            continue
        for r in read_csv(p):
            if taken_down(r):
                print(f"  掲載削除の依頼で外す: {r['法人の名称'].strip()} {r['事業所名'].strip()}")
                continue
            pref, city = r["都道府県名"].strip(), r["市区町村名"].strip()
            conn.execute("""INSERT INTO offices
                (kind,office_no,name,name_kana,name_core,corp,corp_no,corp_key,
                 pref,city,city_key,addr,addr2,tel,fax,url,lat,lon,capacity,days,note,kyosei,remarks,area_code)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                kind, r["事業所番号"].strip(), r["事業所名"].strip(), r.get("事業所名カナ", "").strip(),
                name_core(r["事業所名"]), r["法人の名称"].strip(), r["法人番号"].strip(), corp_key(r["法人の名称"]),
                pref, city, city_key(city), r["住所"].strip(), r.get("方書（ビル名等）", "").strip(),
                r["電話番号"].strip(), r.get("FAX番号", "").strip(), r.get("URL", "").strip(),
                float(r["緯度"]) if r["緯度"].strip() else None,
                float(r["経度"]) if r["経度"].strip() else None,
                capacity(code, r),   # 訪問系・ケアマネは None（定員列に日付などが入り、合計4千万人分になる＝定員ではない）
                r.get("利用可能曜日", "").strip(), r.get("利用可能曜日特記事項", "").strip(),
                r.get("高齢者の方と障害者の方が同時一体的に利用できるサービス", "").strip(),
                r.get("備考", "").strip(), r["都道府県コード又は市町村コード"].strip()))
            n_off += 1

    n_counts = 0
    last_seen: dict = {}
    for tp in tps:
        for code, kind in KINDS.items():
            p = RAW / tp / f"{code}.csv"
            if not p.exists():
                continue
            tally: dict = {}
            for r in read_csv(p):
                pref, city = r["都道府県名"].strip(), r["市区町村名"].strip()
                ck = city_key(city)
                tally[(pref, ck)] = tally.get((pref, ck), 0) + 1
                no = r["事業所番号"].strip()
                if no and not taken_down(r):
                    last_seen[(kind, no)] = (tp, r["事業所名"].strip(), pref, city, ck,
                                             r["法人の名称"].strip(), r["法人番号"].strip(),
                                             corp_key(r["法人の名称"]), capacity(code, r))
            for (pref, ck), n in tally.items():
                conn.execute("INSERT INTO counts (tp,kind,pref,city_key,n) VALUES (?,?,?,?,?)", (tp, kind, pref, ck, n))
                n_counts += 1

    latest_nos = {(k, no) for k, no in conn.execute("SELECT kind, office_no FROM offices WHERE office_no <> ''")}
    n_gone = 0
    for (kind, no), (tp, name, pref, city, ck, corp, corp_no, ckey, cap) in last_seen.items():
        if (kind, no) in latest_nos:
            continue
        conn.execute("INSERT INTO gone (kind,office_no,name,pref,city,city_key,corp,corp_no,corp_key,capacity,last_tp)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (kind, no, name, pref, city, ck, corp, corp_no, ckey, cap, tp))
        n_gone += 1

    meta = {
        "latest_tp": latest,
        "latest_label": tp_label(latest) + "時点",
        "timepoints": json.dumps(tps),
        "tp_labels": json.dumps({t: tp_label(t) for t in tps}, ensure_ascii=False),
        "kinds": json.dumps(list(KINDS.values()), ensure_ascii=False),
        "offices": str(n_off), "counts_rows": str(n_counts), "gone_rows": str(n_gone),
        "corps": str(conn.execute("SELECT count(DISTINCT corp_key) FROM offices WHERE corp_key <> ''").fetchone()[0]),
        "source_url": SRC_URL, "attribution": ATTRIBUTION,
        "built_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "cap_kinds": json.dumps([KINDS[c] for c in KINDS if c in CAP_CODES], ensure_ascii=False),
    }
    # トップページの集計は**取り込み時に計算して meta に埋める**。
    # 73,098件を毎リクエスト GROUP BY すると heteml で18秒かかった（2026-09-22 実測。他ページは0.25秒）。
    nat = {"kinds": {}, "total": 0, "capacity": 0, "series": {}, "gone": {}}
    for kind, n, cap, nocap in conn.execute("SELECT kind, count(*), sum(capacity), sum(capacity IS NULL) FROM offices GROUP BY kind"):
        nat["kinds"][kind] = {"n": n, "cap": int(cap or 0), "nocap": int(nocap or 0)}; nat["total"] += n; nat["capacity"] += int(cap or 0)
    for tp, kind, n in conn.execute("SELECT tp, kind, sum(n) FROM counts GROUP BY tp, kind ORDER BY tp"):
        nat["series"].setdefault(kind, {})[tp] = n
    for tp, kind, n, cap in conn.execute("SELECT last_tp, kind, count(*), sum(capacity) FROM gone GROUP BY last_tp, kind ORDER BY last_tp"):
        nat["gone"].setdefault(tp, {})[kind] = {"n": n, "cap": int(cap or 0)}
    main_kind = list(KINDS.values())[0]
    top = [dict(corp_key=ck, corp=corp, n=n, np=np_) for ck, corp, n, np_ in conn.execute(
        "SELECT corp_key, max(corp), count(*) n, count(DISTINCT pref) FROM offices WHERE kind=? AND corp_key <> '' GROUP BY corp_key ORDER BY n DESC LIMIT 20", (main_kind,))]
    cities = conn.execute("SELECT DISTINCT pref, city_key FROM offices").fetchall()
    has = {}
    for kind, pref, ck in conn.execute("SELECT DISTINCT kind, pref, city_key FROM offices"):
        has.setdefault(kind, set()).add((pref, ck))
    zero = {k: sum(1 for c in cities if c not in has.get(k, set())) for k in KINDS.values()}
    meta.update({
        "nat_json": json.dumps(nat, ensure_ascii=False),
        "top_corps_json": json.dumps(top, ensure_ascii=False),
        "ncorp_main": str(conn.execute("SELECT count(DISTINCT corp_key) FROM offices WHERE kind=? AND corp_key <> ''", (main_kind,)).fetchone()[0]),
        "zero_json": json.dumps(zero, ensure_ascii=False),
        "corp_no_blank": str(conn.execute("SELECT count(*) FROM offices WHERE corp_no = ''").fetchone()[0]),
        "pref_counts_json": json.dumps({p: n for p, n in conn.execute("SELECT pref, count(*) FROM offices GROUP BY pref")}, ensure_ascii=False),
    })
    conn.executemany("INSERT INTO meta (k,v) VALUES (?,?)", list(meta.items()))
    print(f"携帯番号を消した行 {scrub_mobile(conn)}")
    conn.commit()

    print(f"最新時点 {latest}（{tp_label(latest)}） / 事業所 {n_off:,}件 / 件数表 {n_counts:,}行 / 消えた番号 {n_gone:,}件")
    for kind, n, ncity, ncap, cap in conn.execute(
            "SELECT kind, count(*), count(DISTINCT pref||city_key), sum(capacity IS NOT NULL), sum(capacity) FROM offices GROUP BY kind"):
        print(f"  {kind}: {n:,}件 / {ncity:,}市区町村 / 定員あり {ncap:,}件（計{int(cap or 0):,}人）")
    miss = conn.execute("SELECT count(*) FROM offices WHERE lat IS NULL OR lon IS NULL").fetchone()[0]
    print(f"  緯度経度が無い: {miss}件")
    for t in tps:
        for kind, n in conn.execute("SELECT kind, sum(n) FROM counts WHERE tp=? GROUP BY kind", (t,)):
            print(f"  {tp_label(t)} {kind}: {n:,}")
    for kind, n in conn.execute("SELECT kind, count(*) FROM gone GROUP BY kind"):
        print(f"  消えた {kind}: {n:,}")
    conn.execute("VACUUM")
    conn.close()
    print(f"→ {OUT} ({OUT.stat().st_size/1048576:.1f}MB)")
    return 0


if __name__ == "__main__":
    if "--scrub-only" in sys.argv:  # 作り直さず、いまの SQLite から携帯番号だけ消す
        import sqlite3 as _s
        _c = _s.connect(str(OUT))
        print(f"携帯番号を消した行 {scrub_mobile(_c)}"); _c.commit(); _c.execute("VACUUM"); _c.close(); sys.exit(0)
    raise SystemExit(main())
