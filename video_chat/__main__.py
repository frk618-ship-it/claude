"""python -m video_chat serve | create-admin"""
import argparse
import getpass
import os
import sys

from .server import ApiError, Lumi, make_server


def main(argv=None):
    p = argparse.ArgumentParser(prog="video_chat", description="Lumi 視訊交友網站")
    p.add_argument("--db", default=os.environ.get("LUMI_DB", "data/video_chat/lumi.sqlite3"), help="SQLite 資料庫路徑")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="啟動網站")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--https", action="store_true", help="網站以 HTTPS 對外時使用:cookie 只經加密連線傳送")
    s.add_argument("--trust-proxy", action="store_true", help="前面有自己的反向代理時使用:從 X-Forwarded-For 取得訪客 IP")
    a = sub.add_parser("create-admin", help="建立管理員,或把既有會員升為管理員並重設密碼")
    a.add_argument("email")
    a.add_argument("--nick", default="管理員")
    args = p.parse_args(argv)

    app = Lumi(args.db)
    if args.cmd == "create-admin":
        pw = os.environ.get("LUMI_ADMIN_PASSWORD") or getpass.getpass("管理員密碼(至少 10 個字元):")
        try:
            app.create_admin(args.email, pw, args.nick)
        except ApiError as e:
            sys.exit(f"失敗:{e}")
        print(f"管理員已就緒:{args.email}")
        return
    srv = make_server(app, args.host, args.port, https=args.https, trust_proxy=args.trust_proxy)
    print(f"Lumi 已啟動:http://{args.host}:{srv.server_address[1]}(後台 /admin.html)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
