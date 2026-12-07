# -*- coding: utf-8 -*-
"""GitHub 域名纠偏 CONNECT 代理（仅本机回环，不改系统设置）。

背景：本机所在网络的 DNS 把 github.com 等域名解析到拦截服务器
（返回自签 localhost 证书），导致 TLS 校验失败。本脚本通过阿里公共
DoH 解析真实 IP，在本机提供标准 HTTP CONNECT 代理；git/gh 设置
HTTPS_PROXY 指向本代理后，TLS 仍是端到端直连官方服务器，证书校验
保持开启，不降级任何安全性。

用法:
    python netfix.py             # 前台运行，打印 LISTEN 端口后持续服务
    python netfix.py --print     # 只解析并打印真实 IP，不监听

程序内使用:
    import netfix
    port = netfix.start_proxy()  # 后台线程启动，返回端口
"""
import json
import socket
import threading
import urllib.request

DOH = "https://dns.alidns.com/resolve?name={}&type=A"
DOMAINS = {
    "github.com",
    "api.github.com",
    "codeload.github.com",
    "objects.githubusercontent.com",
    "raw.githubusercontent.com",
    "ssh.github.com",
    "uploads.github.com",
    "github.githubassets.com",
    "avatars.githubusercontent.com",
}
_cache = {}
_lock = threading.Lock()


def _probe(ip, domain, port=443, timeout=6):
    """TCP 连通不够：必须完成 TLS 并拿到 HTTP 响应才算可用。"""
    import ssl
    try:
        s = socket.create_connection((ip, port), timeout=timeout)
        w = ssl.create_default_context().wrap_socket(
            s, server_hostname=domain)
        w.sendall(f"HEAD / HTTP/1.1\r\nHost: {domain}\r\n"
                  f"Connection: close\r\n\r\n".encode())
        head = w.recv(64)
        w.close()
        return head.startswith(b"HTTP/")
    except (OSError, ssl.SSLError):
        return False


# github.com 官方地址段（DoH 结果不稳定时补充候选，仍逐一验证）
FALLBACK = {
    "github.com": ["20.205.243.166", "140.82.121.3", "20.200.245.247",
                   "4.208.26.197", "20.26.156.215", "20.27.177.113"],
}


def resolve(domain):
    with _lock:
        if domain in _cache:
            return _cache[domain]
    ips = []
    try:
        req = urllib.request.Request(DOH.format(domain),
                                     headers={"User-Agent": "bus-stats"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        ips = [a["data"] for a in data.get("Answer", [])
               if a.get("type") == 1]
    except Exception:  # noqa: BLE001
        pass
    for extra in FALLBACK.get(domain, []):
        if extra not in ips:
            ips.append(extra)
    for ip in ips:
        if _probe(ip, domain):
            with _lock:
                _cache[domain] = ip
            return ip
    raise RuntimeError(f"无法解析/连通 {domain}")


def pipe(src, dst):
    try:
        while True:
            buf = src.recv(65536)
            if not buf:
                break
            dst.sendall(buf)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def handle(client):
    try:
        client.settimeout(30)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = client.recv(4096)
            if not chunk:
                client.close()
                return
            data += chunk
            if len(data) > 65536:
                client.close()
                return
        line = data.split(b"\r\n", 1)[0].decode("latin1")
        parts = line.split()
        if len(parts) < 2 or parts[0].upper() != "CONNECT":
            client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            client.close()
            return
        hostport = parts[1]
        host, _, port = hostport.rpartition(":")
        port = int(port or 443)
        if host in DOMAINS:
            upstream = None
            for _ in range(4):  # 失效地址自动剔除后换下一个
                try:
                    target_ip = resolve(host)
                except RuntimeError:
                    break
                try:
                    upstream = socket.create_connection(
                        (target_ip, port), timeout=12)
                    break
                except OSError:
                    with _lock:
                        _cache.pop(host, None)
            if upstream is None:
                client.close()
                return
        else:
            upstream = socket.create_connection((host, port), timeout=20)
        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        client.settimeout(None)
        upstream.settimeout(None)
        threading.Thread(target=pipe, args=(client, upstream),
                         daemon=True).start()
        pipe(upstream, client)
    except (OSError, ValueError):
        try:
            client.close()
        except OSError:
            pass


def start_proxy(bind="127.0.0.1", port=0):
    """启动代理线程，返回实际监听端口。"""
    l = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    l.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    l.bind((bind, port))
    l.listen(64)
    actual = l.getsockname()[1]

    def loop():
        while True:
            try:
                client, _ = l.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(client,),
                             daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return actual


def main():
    import sys
    import time
    for d in sorted(DOMAINS):
        try:
            print(f"{d} -> {resolve(d)}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{d} ERR {e}", flush=True)
    if "--print" in sys.argv:
        return
    port = start_proxy()
    print(f"LISTEN 127.0.0.1:{port}", flush=True)
    print("READY", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
