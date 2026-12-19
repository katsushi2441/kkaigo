#!/usr/bin/env python3
"""kappstore の出品名だけを変える（2026-12-19 ユーザー決定: 17種別に合わせた名前）。
台帳 apps.json を取り、退避し、id が一致する1件の name だけを書き換えて戻す。
  /usr/bin/python3 scripts/rename_on_kappstore.py          # 見るだけ
  /usr/bin/python3 scripts/rename_on_kappstore.py --go     # 書き換える
"""
import datetime, ftplib, io, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_ID = "57aebd041b7bab37"
OLD = "Kurage 訪問介護・ケアマネナビ（住所→近くの訪問介護・ケアマネ事業所・消えた事業所つき・PHP1ファイル）"
NEW = "Kurage 介護事業所ナビ（住所→近くの特養・老健・デイ・訪問介護など17種別・定員つき・PHP1ファイル）"
REMOTE = "/web/kappstore_exbridge_jp/kapp_data"

for line in open("/home/kojima/work/aixec/.env", encoding="utf-8"):
    if "=" in line and not line.startswith("#"):
        k, v = line.rstrip("\n").split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))
f = ftplib.FTP(os.environ["FTP_HOST"], timeout=300)
f.login(os.environ["FTP_USER"], os.environ["FTP_PASS"])
f.cwd(REMOTE)
buf = io.BytesIO(); f.retrbinary("RETR apps.json", buf.write); raw = buf.getvalue()
data = json.loads(raw)
hits = [a for a in data["apps"] if a.get("id") == APP_ID]
if len(hits) != 1:
    sys.exit(f"id {APP_ID} が {len(hits)} 件")
app = hits[0]
print("今の名前:", app.get("name"))
print("項目:", sorted(app.keys()))
if app.get("name") != OLD:
    sys.exit("今の名前が想定と違うので止める")
if "--go" not in sys.argv:
    print("見るだけ（--go で書き換える）"); f.quit(); sys.exit(0)
stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
os.makedirs(f"{ROOT}/store", exist_ok=True)
bak = f"{ROOT}/store/apps_backup_{stamp}.json"; open(bak, "wb").write(raw)
n = len(data["apps"]); app["name"] = NEW
f.storbinary("STOR apps.json", io.BytesIO(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
f.quit()
print(f"書き換えた（台帳 {n} 件のまま・退避 {bak}）")
