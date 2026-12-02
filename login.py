"""扫码登录米家，凭据只存在本项目的 auth/auth.json（不写到 ~/.config）。"""
from pathlib import Path

import qrcode
from mijiaAPI import mijiaAPI

HERE = Path(__file__).parent
AUTH = HERE / "auth" / "auth.json"
QR_PNG = HERE / "auth" / "login-qr.png"

api = mijiaAPI(str(AUTH))
data = api._get_qr_login_data()
if data.get("refreshed"):
    print("token 仍有效，已刷新，无需扫码")
else:
    QR_PNG.parent.mkdir(exist_ok=True)
    qrcode.make(data["loginUrl"]).save(QR_PNG)
    print(f"QR saved: {QR_PNG}", flush=True)
    api._complete_qr_login(data)
    QR_PNG.unlink(missing_ok=True)
    print("登录成功", flush=True)
