# Clash 分流与流量管家 v1.1.0

查看哪些软件在消耗 Clash 节点流量，区分上传、下载和直连，按进程或域名设置分流。可以直接使用本地面板，也可以安装为 Codex Skill。

## 下载

[下载 v1.1.0（Windows 与 macOS）](../../releases/latest)。解压完整 ZIP 后运行对应系统的启动文件。请先准备自己的 Clash Verge Rev 订阅。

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
- **自动分流**默认关闭。开启后，管家用当前物理网卡对识别到的下载域名做 TLS 握手验证。Windows 选择有 IPv4 默认路由的活动物理网卡，可以是 Wi-Fi 或网线。探测通过后才加入该域名的自动直连规则。探测失败沿用原路由。检测到网络变化后会清除旧结果并重测，也可点击「重新检测当前网络」。
- **节点故障切换**默认关闭。开启后，检测主选择组当前节点，连续三次失败才按美国、日本、新加坡依次找备用节点。
- **运行时规则**保留 Clash 的订阅和全局脚本。管家不会自动切换 TUN。需要撤回时在面板用「恢复初始」移除管家规则，再退出。若已退出，可在 Clash 重新载入自己的订阅。一个 Clash 内核只由一份管家管理。
- **数据位置**Windows 为 `%LOCALAPPDATA%\Clash Traffic Manager\`，macOS 为 `~/Library/Application Support/Clash Traffic Manager/`。这些目录存有本机统计和分流设置。发行包只包含源码与说明。

端口冲突时，Windows 可运行 `start.bat --port 17892`，macOS 可运行 `./start.command --port 17892`。特殊安装可传 `--clash-dir`，Windows 使用 `--controller-port` 检查本机配置中的控制端口，macOS 也可传 `--controller-socket`。用 `python scripts/server.py --help` 查看参数。

## 验证与许可

运行 `python -B tests/smoke.py` 可用模拟的本机 Mihomo 测试启动、流量读取、控制接口权限、规则载入和恢复。这项测试使用模拟控制接口，无需真实订阅。已在 macOS 上验证连接真实 Clash，Windows 的桌面提醒和物理网卡探测仍待真机验证。项目源码采用 [MIT 许可证](LICENSE)。
