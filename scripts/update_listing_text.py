#!/usr/bin/env python3
"""kappstore の出品の説明文（summary）と本文（body）だけを差し替える（2026-12-19 ユーザー「直して」: 17種別に合わせる）。
  /usr/bin/python3 scripts/update_listing_text.py --go
"""
import datetime, ftplib, io, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_ID = "57aebd041b7bab37"
for line in open("/home/kojima/work/aixec/.env", encoding="utf-8"):
    if "=" in line and not line.startswith("#"):
        k, v = line.rstrip("\n").split("=", 1); os.environ.setdefault(k, v.strip().strip('"').strip("'"))
summary = open(f"{ROOT}/store/summary_new.txt", encoding="utf-8").read().strip()
body = open(f"{ROOT}/store/body_new.md", encoding="utf-8").read()
f = ftplib.FTP(os.environ["FTP_HOST"], timeout=300); f.login(os.environ["FTP_USER"], os.environ["FTP_PASS"])
f.cwd("/web/kappstore_exbridge_jp/kapp_data")
buf = io.BytesIO(); f.retrbinary("RETR apps.json", buf.write); raw = buf.getvalue(); data = json.loads(raw)
hits = [a for a in data["apps"] if a.get("id") == APP_ID]
assert len(hits) == 1
if "--go" not in sys.argv:
    print("見るだけ"); f.quit(); sys.exit(0)
bak = f"{ROOT}/store/apps_backup_{datetime.datetime.now():%Y%m%d_%H%M%S}.json"; open(bak, "wb").write(raw)
hits[0]["summary"] = summary; hits[0]["body"] = body
hits[0]["updated_at"] = int(datetime.datetime.now().timestamp())  # 台帳は UNIX 時刻（数値）
f.storbinary("STOR apps.json", io.BytesIO(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
f.quit(); print(f"差し替えた（台帳 {len(data['apps'])} 件・退避 {bak}）")
