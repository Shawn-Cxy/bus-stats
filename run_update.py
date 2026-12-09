# -*- coding: utf-8 -*-
"""每日更新入口：采集 → 分析 → 提交并推送到 GitHub（Pages 自动发布）。

由 Windows 计划任务每 10 分钟调用一次；离线期间漏掉的轮次会在
下次运行时从服务器历史接口自动补回。

公司网络 DNS 会劫持 github.com，推送前在本进程内启动 netfix
纠偏代理（仅本机回环，TLS 端到端加密校验不降级）。
"""
import os
import subprocess
import sys

# pythonw.exe 无控制台时 sys.stdout/stderr 为 None，print 会抛错；
# 统一重定向到日志文件，保证无窗口运行稳定。
if sys.stdout is None or sys.stderr is None:
    _log = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "data", "update.log"), "a",
                encoding="utf-8", buffering=1)
    sys.stdout = _log
    sys.stderr = _log

ROOT = os.path.dirname(os.path.abspath(__file__))

# —— 单实例锁：防止定时任务与手动运行并发操作 git ——
LOCK_FILE = os.path.join(ROOT, "data", "update.lock")
_lock_handle = None


def acquire_lock():
    global _lock_handle
    os.makedirs(os.path.dirname(LOCK_FILE), exist_ok=True)
    import time
    try:
        if os.path.exists(LOCK_FILE):
            age = time.time() - os.path.getmtime(LOCK_FILE)
            if age < 900:  # 15分钟内的锁视为有实例在跑
                print("已有更新实例在运行，本次退出")
                sys.exit(0)
            # 过期锁（上次异常退出残留），接管
        _lock_handle = open(LOCK_FILE, "w", encoding="utf-8")
        _lock_handle.write(str(os.getpid()))
        _lock_handle.flush()
    except OSError:
        sys.exit(0)


def release_lock():
    try:
        if _lock_handle:
            _lock_handle.close()
        if os.path.exists(LOCK_FILE):
            os.remove(LOCK_FILE)
    except OSError:
        pass


GIT_CANDIDATES = [
    r"C:\Program Files\Git\cmd\git.exe",
    "git",
]
# Windows: 隐藏所有子进程控制台窗口（git/python 均不弹窗）
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _popen_kwargs():
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        return {"creationflags": NO_WINDOW, "startupinfo": si}
    return {}


def find_git():
    for g in GIT_CANDIDATES:
        try:
            r = subprocess.run([g, "--version"], capture_output=True,
                               **_popen_kwargs())
            if r.returncode == 0:
                return g
        except OSError:
            continue
    return None


def run(cmd, env=None, check=True):
    print("+", " ".join(str(c) for c in cmd[:3]), flush=True)
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       **_popen_kwargs())
    if r.stdout:
        print(r.stdout.strip(), flush=True)
    if r.stderr:
        print(r.stderr.strip(), flush=True)
    if check and r.returncode != 0:
        sys.exit(r.returncode)
    return r.returncode


def main():
    # 双游戏：单个游戏接口失败不阻塞另一个游戏的更新
    run([sys.executable, os.path.join(ROOT, "collector.py")], check=False)
    run([sys.executable, os.path.join(ROOT, "collector_alt.py")], check=False)
    run([sys.executable, os.path.join(ROOT, "analyze.py")], check=False)

    git = find_git()
    if not git:
        print("Git 不可用，跳过云端推送（本地数据已更新）")
        return
    has_remote = subprocess.run([git, "remote"], cwd=ROOT,
                                capture_output=True, text=True,
                                **_popen_kwargs())
    if not has_remote.stdout.strip():
        print("未配置远程仓库，跳过推送（本地数据已更新）")
        return

    # 进程内启动纠偏代理（公司网络 DNS 劫持 github.com）
    env = dict(os.environ)
    try:
        sys.path.insert(0, ROOT)
        import netfix
        port = netfix.start_proxy()
        env["HTTPS_PROXY"] = f"http://127.0.0.1:{port}"
        env["HTTP_PROXY"] = f"http://127.0.0.1:{port}"
    except Exception as e:  # noqa: BLE001
        print(f"纠偏代理未启动（{e}），按系统网络直接推送")
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"

    run([git, "add", "data", "site", ".gitignore", "README.md",
         "collector.py", "collector_alt.py", "analyze.py",
         "analyze_cluster.py", "run_update.py",
         "netfix.py", "auth_server.py", ".github"], env=env, check=False)
    diff = subprocess.run([git, "diff", "--cached", "--quiet"], cwd=ROOT,
                          capture_output=True, **_popen_kwargs())
    if diff.returncode == 0:
        print("无变化，跳过提交")
        return
    run([git, "commit", "-m", "auto: 数据更新"], env=env, check=False)
    # 与云端每小时任务并存：用 merge 整合，数据文件冲突时以本地为准
    # （本地每次都从服务器全量补齐，是云端数据的超集，覆盖不丢轮次）
    rc = run([git, "pull", "--no-rebase", "--no-edit"], env=env, check=False)
    if rc != 0:
        conflicts = subprocess.run(
            [git, "diff", "--name-only", "--diff-filter=U"],
            cwd=ROOT, capture_output=True, text=True, **_popen_kwargs())
        files = [f for f in conflicts.stdout.splitlines() if f.strip()]
        if not files:
            print("拉取失败（可能网络波动），无冲突，直接尝试推送")
        else:
            data_files = [f for f in files
                          if f.startswith("data/rounds/")
                          or f.startswith("data/xingqiong/")
                          or f in ("site/data.json", "site/xingqiong.json")]
            other = [f for f in files if f not in data_files]
            if other:
                print(f"非数据文件冲突，放弃合并等待人工处理: {other}")
                run([git, "merge", "--abort"], env=env, check=False)
            else:
                for f in data_files:
                    run([git, "checkout", "--ours", f], env=env, check=False)
                    run([git, "add", f], env=env, check=False)
                run([git, "commit", "--no-edit"], env=env, check=False)
    rc = run([git, "push"], env=env, check=False)
    if rc != 0:
        print("推送失败（可能离线），下次运行时自动重试")


if __name__ == "__main__":
    acquire_lock()
    try:
        main()
    finally:
        release_lock()
