# -*- coding: utf-8 -*-
"""每日更新入口：采集 → 分析 → 提交并推送到 GitHub（Pages 自动发布）。

由 Windows 计划任务每 10 分钟调用一次；离线期间漏掉的轮次会在
下次运行时从服务器历史接口自动补回。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def run(cmd, check=True):
    print("+", " ".join(cmd))
    r = subprocess.run(cmd, cwd=ROOT)
    if check and r.returncode != 0:
        sys.exit(r.returncode)
    return r.returncode


def main():
    run([sys.executable, os.path.join(ROOT, "collector.py")])
    run([sys.executable, os.path.join(ROOT, "analyze.py")])
    # Git 推送（未配置远程时跳过，仅本地更新）
    git = "git"
    has_remote = subprocess.run(
        [git, "remote"], cwd=ROOT, capture_output=True, text=True)
    if has_remote.returncode != 0:
        print("Git 不可用，跳过云端推送（本地数据已更新）")
        return
    if not has_remote.stdout.strip():
        print("未配置远程仓库，跳过推送（本地数据已更新）")
        return
    run([git, "add", "data", "site/data.json"], check=False)
    diff = subprocess.run([git, "diff", "--cached", "--quiet"], cwd=ROOT)
    if diff.returncode == 0:
        print("无变化，跳过提交")
        return
    run([git, "commit", "-m", "auto: 数据更新"], check=False)
    rc = run([git, "push"], check=False)
    if rc != 0:
        print("推送失败（可能离线），下次运行时自动重试")


if __name__ == "__main__":
    main()
