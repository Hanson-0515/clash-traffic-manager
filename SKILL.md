---
name: clash-traffic-manager
description: 在 Windows 或 macOS 上启动、检查和排查用户自己的 Clash Verge Rev 流量管家。用于查看应用和域名的代理用量、大流量提醒、直连分流及节点故障切换。
---

# Clash 流量管家

- 需要 Python 3.9 或更新版本，以及已载入用户自己的订阅的 Clash Verge Rev（Mihomo）。Windows 通过 Clash 的本机 HTTP 外部控制接口，macOS 也可以使用本机 Unix socket。
- 启动前先通过 `/api/ping` 确认 `app` 为 `clash-traffic-manager`。默认面板在 `http://127.0.0.1:17891`。Windows 用 `start.bat`，macOS 用 `start.command`，也可在持久终端运行 `python scripts/server.py`。启动后确认 `/api/state` 中的 `connected`。
- Windows 显示未连接时，先检查 Clash 是否已载入订阅，以及「设置 → Clash 设置 → 外部控制」是否在回环地址监听。面板端口和 Clash 控制端口是两个不同的端口。管家读取本机生成配置中的密钥。
- 用应用、域名、上传下载增量和分流记录定位耗流来源。手动规则优先于自动判断。修改后用新连接核对实际命中的规则或出站节点。
- 规则载入失败时读取 `rules_error`。换网络后，如未触发测量，可用「重新检测当前网络」。代理模式和虚拟网卡以用户从 Clash 选择的状态为准。
- 分享诊断结果时只包含必要计数和域名。订阅链接、控制密钥及本机历史留在机器上。

平台安装、故障排查及恢复见 [README.md](README.md)。
