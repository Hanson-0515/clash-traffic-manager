# Clash 分流与流量管家 v1.2.0

查看哪些软件在消耗 Clash 节点流量，区分上传、下载和直连，按进程或域名设置分流，并提供**影音优先自适应限速**、**🌙 睡觉全速下载开关**、**浏览器大文件自动切 Wi-Fi** 与**多分组慢/断节点自动切换**。可以直接使用本地面板，也可以安装为 Skill。

## 下载

[下载 v1.2.0（Windows 与 macOS）](https://github.com/Hanson-0515/clash-traffic-manager/releases/latest)。解压完整 ZIP 后运行对应系统的启动文件。请先准备自己的 Clash Verge Rev 订阅。

## Windows 快速开始

1. 在 Windows 10 或 11 安装 [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev/releases) 和 [Python 3.9 或更新版本](https://www.python.org/downloads/windows/)，启动 Clash 并载入自己的订阅。
2. 在 Clash Verge 的「设置 → Clash 设置 → 外部控制」开启外部控制，监听地址用 `127.0.0.1:9097` 或其他空闲的回环端口。可保留已有 ASCII 密钥，或为本机控制接口设置自己的密钥。保存后确认 Clash 已应用改动。管家从 Clash 生成的本机配置读取地址和密钥。
3. 解压这个 ZIP，双击 `start.bat`。浏览器会打开 [本机管家面板](http://127.0.0.1:17891/)。保留命令提示符窗口以记录流量，按 `Ctrl+C` 停止。

面板显示未连接时，检查外部控制开关、端口和 Clash 是否正在运行。Clash 的外部控制端口通常是 **9097**，管家的面板端口是 **17891**，二者可分别设置。将外部控制绑定到回环地址，供这台电脑使用。[Clash Verge Rev 外部控制说明](https://www.clashverge.dev/faq/other.html)

## macOS

需要 Python 3.9 或更新版本和已载入订阅的 Clash Verge Rev。解压后双击 `start.command`，或在目录中运行 `python3 scripts/server.py --open`。默认会寻找 Clash 的本机 Unix socket，也可使用配置中的本机 HTTP 外部控制。

## 安装 Codex Skill

Windows 把整个 `clash-traffic-manager` 文件夹放进 `%USERPROFILE%\.codex\skills\`，macOS 放进 `~/.codex/skills/`。如自定义了 `CODEX_HOME`，使用该目录下的 `skills`。保留文件夹名。重开 Codex 后可输入 `$clash-traffic-manager`，例如请它检查哪个程序在持续消耗节点流量。单独运行面板无需安装 Codex。

## 功能与运行方式

- **账单与提醒**显示 Clash 能看到的连接。节点流量是采样估计，套餐扣量以订阅服务商为准。大流量提醒默认开启，同一进程在一段连续活动中每累计 500 MiB 节点流量写一条记录。桌面提醒的显示受系统通知权限和勿扰设置影响。
- **Windows 软件分流**按 Clash 提供的可执行文件名识别进程。列表来自正在运行或有流量记录的进程，同名可执行文件使用同一规则。没有进程信息时可按域名分流。
- **影音优先防卡顿与睡觉全速开关（v1.2.0 新增）**：通过本地 SOCKS5 预约式平滑限速代理（`CTM-限速直连`，支持绕过 TUN Fake-IP 的物理网卡直连 DNS）自动给百度网盘/迅雷/Steam 等下载软件限速。听音乐/看视频或路由器延迟飙升时自动降速（最低可至 `10% / 0.5 MB/s`），无影音时自动放开全速；面板顶部提供一键 **🌙 睡觉全速下载** 开关，取消管家施加的下载限速。
- **自动分流与防偷跑（v1.2.0 增强）**：开启全自动托管后，管家用当前物理网卡对下载域名（含浏览器单域名 `>= 8 MB` 大文件下载，自动避开 Google/AI/YouTube 等保护域名）做 TLS 握手验证，直连通过即自动切至家里 Wi-Fi；规则生效或唤醒重载后自动清理绕过限速或偷跑代理的旧连接。
- **多分组慢/断节点自动切换（v1.2.0 增强）**：开启后同时巡检主分组及 `AI`、`Google`、`兜底分流` 等选择组，遇断线或连续高延迟（`>= 450 ms`）自动切换至明显更快的健康节点。
- **运行时规则**保留 Clash 的订阅和全局脚本。管家不会自动切换 TUN。需要撤回时在面板用「恢复初始」移除管家规则，再退出。若已退出，可在 Clash 重新载入自己的订阅。一个 Clash 内核只由一份管家管理。
- **DNS**：限速代理遇到系统 DNS 解析失败或只返回 Clash Fake-IP 时，会尝试通过物理网卡向内置公共 DNS 查询目标域名。
- **数据位置**Windows 为 `%LOCALAPPDATA%\Clash Traffic Manager\`，macOS 为 `~/Library/Application Support/Clash Traffic Manager/`。这些目录存有本机统计和分流设置。发行包只包含源码与说明。

端口冲突时，Windows 可运行 `start.bat --port 17892`，macOS 可运行 `./start.command --port 17892`。特殊安装可传 `--clash-dir`，Windows 使用 `--controller-port` 检查本机配置中的控制端口，macOS 也可传 `--controller-socket`。用 `python scripts/server.py --help` 查看参数。

## 验证与许可

运行 `python3 -B tests/smoke.py` 与 `python3 -B -m unittest discover -s tests -p "test_*.py" -v`。测试使用模拟 Clash 接口，覆盖本地控制接口、限速数值、规则载入和撤回，以及并发限速、Fake-IP 识别和 `EMFILE` 恢复。Windows 桌面提醒和物理网卡探测仍待真机验证。项目源码采用 [MIT 许可证](LICENSE)。
