# 梦想巴士 · 每日统计

自动采集 https://zykck.top/dream_bus/ 的逐轮开奖数据，每天统计分析并发布到公网网页（GitHub Pages，任何人可访问，不限局域网）。

- **公网统计页**: https://shawn-cxy.github.io/bus-stats/
- **云端仓库**: https://github.com/Shawn-Cxy/bus-stats （代码+全部数据，每次更新自动推送）
- **本机定时任务**: `BusStatsUpdate`，每 10 分钟采集→分析→推送

## 公司网络注意事项

本网络的 DNS 会把 github.com 解析到拦截服务器（自签证书）。
`netfix.py` 通过阿里公共 DoH 解析真实官方 IP，在 127.0.0.1 提供
CONNECT 代理，`run_update.py` 推送时自动在进程内启用；TLS 端到端
加密校验保持开启，不降级安全性。浏览器直接访问 GitHub 仍可能报
证书错误，需要访问 GitHub 网页时请改用手机热点。
GitHub 授权令牌保存在 `data/gh_token.txt`（已 gitignore，不上传）；
令牌失效时运行 `python auth_server.py` 重新授权。

## 目录结构

```
collector.py      采集器：增量拉取逐轮记录，按天存 CSV，自动去重/补漏
analyze.py        分析器：四项统计 → site/data.json
run_update.py     每日更新入口：采集 → 分析 → git 提交推送
site/index.html   统计网页（精简 UI，读 data.json）
site/data.json    统计结果（每次更新重新生成）
data/rounds/      原始数据，按天一个 CSV（YYYY-MM-DD.csv）
data/collector.log 采集日志（自动截断）
```

## 数据不丢失的保障

- 游戏每分钟一轮、每天 1440 轮；采集器每 10 分钟运行一次。
- 网站历史接口可回溯约 30000 轮（约 21 天），本机关机/断网期间的轮次，
  下次运行时自动从服务器补回，按 session_id 去重，不会重复也不会丢。
- 每次运行会检测相邻记录时间差，发现缺口会写入日志并在网页上提示。
- 官方修正过的记录（corrected）自动以最新版本覆盖。

## 四项统计口径

1. **到达间隔**：相邻两次到达同一站的轮次差（背靠背=1）；按日期筛选时归属后一次到达日期。
2. **高星站分档**：海岛/天空/银河间隔按每 10 轮一档计数；与该站实际出现率推算的
   随机均匀期望对比，观察 ≥ 期望 1.5 倍且样本 ≥ 6 时提示高频档位。
3. **长间隔后再现**：间隔 ≥ T 轮后再现，统计其后 10 轮内再现的历史比例；
   只计入已有下一次出现的事件；比例 ≥ 50%、≥ 基线 1.8 倍且样本 ≥ 8 时给出结论。
   这是历史事实统计，不是预测。
4. **前置窗口**：高星站出现前 10 轮全为普通站时记录窗口；与全量基线对比找共同点
   （倍数 ≥ 1.3 且次数 ≥ 10）。明细仅保留最近 7 天（每次运行时重新生成，过期自动清除），
   长期只保留按周汇总结论。

## 定时任务

Windows 计划任务 `BusStatsUpdate`：每 10 分钟运行 `python run_update.py`。
管理命令：

```powershell
schtasks /Query /TN BusStatsUpdate /V /FO LIST   # 查看
schtasks /Run   /TN BusStatsUpdate               # 立即运行一次
schtasks /Delete /TN BusStatsUpdate /F           # 删除
```

## 云端同步 / 换电脑继续

代码和全部数据都在本 Git 仓库中，每次更新自动 commit + push。
在另一台电脑上：

1. 安装 Python 3 与 Git；
2. `git clone <仓库地址>`；
3. 用千问打开该文件夹即可继续修改；如需该机也参与采集，按上面命令重建计划任务
   （建议只在一台机器上开采集，避免重复推送冲突；多机同时推送时先 `git pull --rebase`）。

## 手动运行

```powershell
python collector.py --backfill   # 首次全量（约21天历史）
python collector.py              # 增量采集
python analyze.py                # 重新生成统计
python run_update.py             # 采集+分析+推送
```

本地预览网页：`python -m http.server 8000 -d site` 后访问 http://localhost:8000
