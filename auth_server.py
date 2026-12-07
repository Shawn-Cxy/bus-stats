# -*- coding: utf-8 -*-
"""本机 GitHub 设备授权页。

公司网络 DNS 劫持 github.com，浏览器无法直接打开授权页。
本服务在 127.0.0.1 提供授权页面：显示一次性授权码与官方链接，
接收用户粘贴的授权结果 token，经 netfix 代理安全提交换取访问令牌，
保存到 data/gh_token.txt（已 gitignore，不会上传）。

用法: python auth_server.py [--port 8765]
"""
import http.server
import json
import os
import sys
import urllib.parse
import urllib.request

import netfix

ROOT = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(ROOT, "data", "gh_token.txt")
CLIENT_ID = "178c6fc778ccc68e1d6a"  # GitHub CLI 官方公开 client_id
STATE = {"device_code": "", "user_code": "", "expires": 0}

PAGE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GitHub 授权 · 巴士统计</title><style>
body{font:15px/1.7 "Microsoft YaHei",sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#1c2430}
.code{font-size:34px;font-weight:700;letter-spacing:4px;background:#f1f5f9;border-radius:10px;padding:14px 20px;text-align:center;font-family:Consolas,monospace}
.step{margin:18px 0;padding:14px;border:1px solid #e3e6ea;border-radius:10px}
a.btn{display:inline-block;background:#2563eb;color:#fff;padding:8px 18px;border-radius:8px;text-decoration:none}
input{width:100%;padding:10px;border:1px solid #cbd5e1;border-radius:8px;font-size:15px;box-sizing:border-box}
button{background:#16a34a;color:#fff;border:none;padding:10px 22px;border-radius:8px;font-size:15px;cursor:pointer;margin-top:10px}
.warn{color:#b45309;font-size:13px}
#msg{margin-top:12px;font-weight:600}
</style></head><body>
<h2>连接 GitHub 账号（一次性授权）</h2>
<div class="step"><b>第 1 步</b>：复制下面的授权码
<div class="code" id="code">__CODE__</div></div>
<div class="step"><b>第 2 步</b>：打开官方授权页并登录 GitHub（没有账号可先注册）<br><br>
<a class="btn" href="https://github.com/login/device" target="_blank">打开 github.com/login/device</a>
<p class="warn">若浏览器提示“您的连接不是私密连接”，是公司网络干扰所致；可改用手机流量/热点打开此链接。输入上面的授权码，按提示点击授权（Authorize）。</p></div>
<div class="step"><b>第 3 步</b>：授权成功后页面会显示一串以 <code>gho_</code> 开头的令牌（或提示授权成功）。
若显示了令牌，请粘贴到下面；若只显示成功没有令牌，直接点“我已完成授权”。<br><br>
<input id="tok" placeholder="粘贴 gho_ 开头的令牌（没有则留空）">
<button onclick="done()">我已完成授权</button>
<div id="msg"></div></div>
<script>
async function done(){
  document.getElementById('msg').textContent='正在确认…';
  const r=await fetch('/finish',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:document.getElementById('tok').value.trim()})});
  const j=await r.json();
  document.getElementById('msg').textContent=j.ok?('✓ 授权成功，账号: '+j.login+'。可以关闭本页。'):('✗ '+j.error);
  document.getElementById('msg').style.color=j.ok?'#16a34a':'#dc2626';
}
</script></body></html>"""


def api(url, data=None, token=None, retries=4):
    headers = {"Accept": "application/json", "User-Agent": "bus-stats"}
    if token:
        headers["Authorization"] = f"token {token}"
    body = urllib.parse.urlencode(data).encode() if data else None
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa: BLE001
            last = e
            host = urllib.parse.urlsplit(url).hostname
            with netfix._lock:
                netfix._cache.pop(host, None)  # 换一个官方地址重试
            import time
            time.sleep(2 * (i + 1))
    raise last


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.replace("__CODE__", STATE["user_code"]))
        else:
            self._send(404, "not found")

    def do_POST(self):
        if self.path != "/finish":
            self._send(404, "not found")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length).decode() or "{}")
            token = (payload.get("token") or "").strip()
            if not token:
                # 设备流程轮询换取 token
                resp = api("https://github.com/login/oauth/access_token", {
                    "client_id": CLIENT_ID,
                    "device_code": STATE["device_code"],
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                })
                token = resp.get("access_token", "")
                if not token:
                    err = resp.get("error", "unknown")
                    hint = {
                        "authorization_pending": "尚未检测到授权，请先在官方页面完成授权后再点。",
                        "slow_down": "请求过快，请稍等几秒再点。",
                        "expired_token": "授权码已过期，请联系助手重新生成。",
                        "access_denied": "授权被拒绝，请重新授权。",
                    }.get(err, err)
                    self._send(200, json.dumps({"ok": False, "error": hint}),
                               "application/json")
                    return
            user = api("https://api.github.com/user", token=token)
            login = user.get("login")
            if not login:
                raise RuntimeError("令牌无效")
            os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(token)
            self._send(200, json.dumps({"ok": True, "login": login}),
                       "application/json")
        except Exception as e:  # noqa: BLE001
            self._send(200, json.dumps({"ok": False, "error": str(e)}),
                       "application/json")


def main():
    port = 8765
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    # 启动纠偏代理（进程内）
    proxy_port = netfix.start_proxy()
    os.environ["HTTPS_PROXY"] = f"http://127.0.0.1:{proxy_port}"
    os.environ["HTTP_PROXY"] = f"http://127.0.0.1:{proxy_port}"
    # 发起设备授权
    resp = api("https://github.com/login/device/code", {
        "client_id": CLIENT_ID, "scope": "repo workflow read:org"})
    STATE["device_code"] = resp["device_code"]
    STATE["user_code"] = resp["user_code"]
    print(f"USER_CODE {resp['user_code']}", flush=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"READY http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
