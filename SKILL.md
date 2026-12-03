---
name: clash-traffic-manager
description: 在 Windows 或 macOS 上启动、检查和排查用户自己的 Clash Verge Rev 流量管家（v1.2.0）。用于查看应用和域名的代理用量、大流量提醒、自动直连分流、影音优先自适应下载限速、睡觉全速下载开关及多分组慢/断节点自动切换。
---

# Clash 流量管家（v1.2.0）

- 需要 Python 3.9 或更新版本，以及已载入用户自己的订阅的 Clash Verge Rev（Mihomo）。Windows 通过 Clash 的本机 HTTP 外部控制接口，macOS 也可以使用本机 Unix socket。
- 启动前先通过 `/api/ping` 确认 `app` 为 `clash-traffic-manager`。默认面板在 `http://127.0.0.1:17891`。Windows 用 `start.bat`，macOS 用 `start.command`，也可在持久终端运行 `python scripts/server.py`。启动后确认 `/api/state` 中的 `connected`。
- Windows 显示未连接时，先检查 Clash 是否已载入订阅，以及「设置 → Clash 设置 → 外部控制」是否在回环地址监听。面板端口和 Clash 控制端口是两个不同的端口。管家读取本机生成配置中的密钥。
- 用应用、域名、上传下载增量和分流记录定位耗流来源。手动规则优先于自动判断。修改后会自动清理绕过限速或偷跑代理的旧连接。
- 内置本地 SOCKS5 预约式限速代理（`CTM-限速直连`，支持绕过 Fake-IP 的物理网卡直连 DNS 解析），可根据当前 Wi-Fi 频段/速率、路由器延迟与影音活跃状态自动给下载软件限速；支持一键切换 **🌙 睡觉全速下载模式**。
- 开启全自动托管后，不仅自动识别下载器和音频管理器，还会对浏览器单域名大下载（`>= 8 MB` 且非 Google/AI 保护域名）自动探测直连并切回家里 Wi-Fi。
- 开启节点故障/慢速切换后，会同时巡检主分组与 `AI` / `Google` / `兜底分流` 等选择组，遇到断线或高延迟（`>= 450 ms`）自动切往更快的健康节点。
- 分享诊断结果时只包含必要计数和域名。订阅链接、控制密钥及本机历史留在机器上。

平台安装、故障排查及恢复见 [README.md](README.md)，历史故障复盘见 [LESSONS_LEARNED.md](LESSONS_LEARNED.md)。
