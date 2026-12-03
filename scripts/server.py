#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机 Clash Verge 流量统计、提醒与分流面板。"""

from concurrent.futures import ThreadPoolExecutor

import argparse
import http.client
import http.server
import ipaddress
import json
import math
import os
import re
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import webbrowser
from pathlib import Path

import bandwidth_limiter
import windows_support

HOST = "127.0.0.1"
PORT = 17891
APP_ID = "clash-traffic-manager"
NODE_CHECK_INTERVAL = 25
NODE_FAILURE_LIMIT = 3
NODE_RETRY_SEARCH_SECONDS = 60
NODE_CHECK_URLS = (
    "https://www.gstatic.com/generate_204",
    "https://cp.cloudflare.com/generate_204",
)
PREFERRED_NODE_REGIONS = (
    ("香港", re.compile(r"🇭🇰|香港|(?<![a-z])(?:hk|hkg|hong\s*kong)(?![a-z])", re.I)),
    ("新加坡", re.compile(r"🇸🇬|新加坡|狮城|獅城|(?<![a-z])(?:sg|sgp|singapore)(?![a-z])", re.I)),
    ("台湾", re.compile(r"🇹🇼|台湾|台灣|台北|(?<![a-z])(?:tw|twn|taiwan|taipei)(?![a-z])", re.I)),
    ("美国", re.compile(r"🇺🇸|美国|美國|美西|美东|美東|(?<![a-z])(?:us|usa|united states)(?![a-z])", re.I)),
    ("日本", re.compile(r"🇯🇵|日本|东京|東京|大阪|(?<![a-z])(?:jp|jpn|japan|tokyo|osaka)(?![a-z])", re.I)),
)
VERSION = "1.2.0"
TRAFFIC_ALERT_BYTES = 500 * 1024 * 1024
TRAFFIC_ALERT_IDLE_SECONDS = 600
IP_BOUND_IF = 25  # macOS Darwin <netinet/in.h>: bind socket directly to physical interface (bypasses TUN)
FAST_WIFI_THRESHOLD_MS = 650

HOME = Path.home()
WINDOWS = sys.platform == "win32"
CONTROLLER_SOCKET = None
CONTROLLER_PORT = None
CLASH_APP_ID = "io.github.clash-verge-rev.clash-verge-rev"
if WINDOWS:
    CV_DIR = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / CLASH_APP_ID
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local") / "Clash Traffic Manager"
else:
    CV_DIR = HOME / "Library" / "Application Support" / CLASH_APP_ID
    DATA_DIR = HOME / "Library" / "Application Support" / "Clash Traffic Manager"
SETTINGS_FILE = DATA_DIR / "settings.json"
STATS_FILE = DATA_DIR / "traffic_stats.json"
RESOURCE_DIR = Path(__file__).resolve().parent
INDEX_HTML = RESOURCE_DIR / "index.html"


# 已知软件中文友好名称、图标、分类与说明词典
KNOWN_APPS = {
    "WeChat.app": ("微信 (WeChat)", "💬", "domestic", "聊天、语音视频通话与文件收发"),
    "QQ.app": ("QQ", "🐧", "domestic", "聊天与群文件传输"),
    "DingTalk.app": ("钉钉", "📎", "domestic", "办公消息与在线会议"),
    "TencentMeeting.app": ("腾讯会议", "📹", "domestic", "高清音视频会议，建议走家里 Wi-Fi"),
    "哔哩哔哩.app": ("哔哩哔哩 (B站)", "📺", "domestic", "高清视频弹幕，走代理极耗流量"),
    "抖音.app": ("抖音", "🎵", "domestic", "短视频刷流，务必走家里 Wi-Fi"),
    "BaiduNetdisk.app": ("百度网盘", "☁️", "domestic", "大文件下载同步，务必走家里 Wi-Fi"),
    "Thunder.app": ("迅雷 (Thunder)", "⚡", "domestic", "BT/P2P 高速下载，极易跑空代理流量"),
    "Quark.app": ("夸克网盘 / 夸克", "📦", "domestic", "网盘大文件下载与视频播放"),
    "NeteaseMusic.app": ("网易云音乐", "🎧", "domestic", "国内在线听歌与无损音质缓存"),
    "网易云音乐·X Studio.app": ("网易云音乐·X Studio", "🎤", "domestic", "AI 歌手与音乐创作"),
    "QQMusic.app": ("QQ音乐", "🎶", "domestic", "国内在线听歌与音频缓存"),
    "KugouMusic.app": ("酷狗音乐", "🎼", "domestic", "国内在线听歌"),
    "VideoFusion-macOS.app": ("剪映专业版", "🎬", "domestic", "视频剪辑素材云同步与云渲染"),
    "Doubao.app": ("豆包 / 豆包内置浏览器", "🤖", "browser", "推荐保持「智能默认」：豆包对话与国内网页走 Wi-Fi，点开国外网页走加速器"),
    "豆包浏览器.app": ("豆包浏览器", "🌐", "browser", "推荐保持「智能默认」：看国内走 Wi-Fi，看国外网页走加速器"),
    "Qianwen.app": ("通义千问", "🤖", "domestic", "阿里国内 AI 助手"),
    "元宝.app": ("腾讯元宝", "🤖", "domestic", "腾讯国内 AI 助手"),
    "同花顺.app": ("同花顺", "📈", "domestic", "国内股票行情交易，走代理反而变慢"),
    "拼多多商家版.app": ("拼多多商家版", "🛒", "domestic", "国内电商后台工作台"),
    "wpsoffice.app": ("WPS Office", "📄", "domestic", "金山办公文档与云盘同步"),
    "ToDesk.app": ("ToDesk 远程控制", "🖥️", "domestic", "远程桌面画面传输，建议走家里 Wi-Fi"),
    "ToDesk AI.app": ("ToDesk AI", "🖥️", "domestic", "ToDesk 辅助组件"),
    "网易有道翻译.app": ("网易有道翻译", "📖", "domestic", "国内词典与翻译软件"),
    "醒图.app": ("醒图", "🖼️", "domestic", "图片编辑与滤镜素材下载"),
    "格式工厂.app": ("格式工厂", "🎞️", "domestic", "音视频格式转换工具"),
    "LocalSend.app": ("LocalSend 局域网互传", "📡", "domestic", "家里 Wi-Fi 局域网传文件"),
    "i4Tools.app": ("爱思助手 (i4Tools)", "📱", "domestic", "苹果固件与驱动下载，体积巨大"),
    "UGit.app": ("UGit 代码助手", "🐙", "domestic", "腾讯 Git 版本管理工具"),

    # macOS 自带系统应用
    "Notes.app": ("苹果备忘录 (Notes)", "📝", "system", "macOS 系统自带备忘录（若绑定了 Gmail 账号会同步海外邮件笔记）"),
    "Maps.app": ("苹果地图 (Maps)", "🗺️", "system", "macOS 系统自带地图"),
    "Weather.app": ("苹果天气 (Weather)", "⛅", "system", "macOS 系统自带天气组件"),
    "Mail.app": ("苹果邮件 (Mail)", "✉️", "system", "macOS 系统自带邮箱客户端"),
    "Music.app": ("Apple Music (音乐)", "🎵", "system", "macOS 系统自带音乐应用"),
    "Podcasts.app": ("苹果播客 (Podcasts)", "🎙️", "system", "macOS 系统自带播客应用"),
    "Calendar.app": ("苹果日历 (Calendar)", "📅", "system", "macOS 系统自带日历同步"),
    "Messages.app": ("苹果信息 (iMessage)", "💬", "system", "macOS 系统自带信息应用"),
    "App Store.app": ("苹果软件商店 (App Store)", "🛍️", "system", "下载更新 Mac 软件，体积大建议走 Wi-Fi"),

    # 音乐制作与音源下载器
    "Splice.app": ("Splice 采样库", "🎵", "audio", "音频采样同步下载，体积大"),
    "Native Access.app": ("Native Access (NI 音源)", "🎹", "audio", "Kontakt 等大型音源下载器（几十GB）"),
    "Waves Central.app": ("Waves Central", "🌊", "audio", "Waves 混音插件下载更新器"),
    "Steinberg Library Manager.app": ("Steinberg 音源管理器", "🎛️", "audio", "Cubase 音色库管理"),
    "Steinberg Activation Manager.app": ("Steinberg 授权管理", "🔑", "audio", "Cubase 正版激活验证"),
    "Cubase 15.app": ("Cubase 15", "🎼", "audio", "宿主音乐制作软件"),
    "Cubase 13.app": ("Cubase 13", "🎼", "audio", "宿主音乐制作软件"),
    "Logic Pro.app": ("Logic Pro", "🎹", "audio", "苹果音乐宿主（含几十GB自带音色库下载）"),
    "MainStage.app": ("MainStage", "🎤", "audio", "苹果现场演出音色软件"),
    "Final Cut Pro.app": ("Final Cut Pro", "🎞️", "audio", "苹果专业视频剪辑软件"),
    "UA Connect.app": ("UA Connect (UAD 插件)", "🎚️", "audio", "Universal Audio 插件下载管理"),
    "Steven Slate Audio Center.app": ("Slate Audio 下载中心", "🔊", "audio", "音频插件下载器"),
    "inMusic Software Center.app": ("inMusic 下载中心", "🔊", "audio", "音频插件与音源下载器"),
    "Muse Hub.app": ("Muse Hub", "🎻", "audio", "MuseScore 音色包下载器"),
    "MuseScore 4.app": ("MuseScore 4", "🎼", "audio", "打谱与乐谱软件"),
    "ADSR Sample Manager.app": ("ADSR 采样管理器", "🎧", "audio", "采样试听与下载"),
    "Aquarius.app": ("Aquarius (Acustica 插件)", "🌊", "audio", "Acustica 超大体积采样插件下载器"),
    "Heavyocity Portal.app": ("Heavyocity 音源下载器", "🥁", "audio", "电影配乐大型音源下载"),
    "Complete Access Hub.app": ("Complete Access Hub", "🎛️", "audio", "Slate/SSL 音频插件管理中心"),
    "Tracktion Download Manager.app": ("Tracktion 下载管理器", "🎚️", "audio", "音频软件下载器"),
    "iLok License Manager.app": ("iLok 授权管理器", "🔐", "audio", "音频插件云授权验证"),
    "SoundID Reference.app": ("SoundID 监听校准", "🎧", "audio", "耳机与音箱声学校准软件"),
    "ACE Studio.app": ("ACE Studio", "🎤", "audio", "AI 歌声合成宿主"),

    # 游戏
    "Steam.app": ("Steam 游戏平台", "🎮", "game", "下游戏建议走家里 Wi-Fi；逛商店/社区卡顿再切加速器"),
    "CrossOver.app": ("CrossOver 模拟器", "🍷", "game", "运行 Windows 游戏与软件"),

    # 浏览器
    "Google Chrome.app": ("Google Chrome 浏览器", "🌐", "browser", "推荐保持「智能默认」：看国内走 Wi-Fi，看 Google 走加速器"),
    "Safari.app": ("Safari 浏览器", "🧭", "browser", "苹果自带浏览器，推荐保持「智能默认」"),

    # AI 与海外服务
    "Antigravity.app": ("Antigravity (当前 AI 助手)", "✨", "ai_foreign", "你正在使用的 AI 助手，请勿切成家里 Wi-Fi 以免断连"),
    "ChatGPT.app": ("ChatGPT 官方客户端", "🧠", "ai_foreign", "OpenAI 海外服务，需走加速器"),
    "Gemini.app": ("Google Gemini", "💎", "ai_foreign", "Google AI 服务，需走加速器"),
    "Telegram.app": ("Telegram (电报)", "✈️", "ai_foreign", "海外即时通讯，需走加速器"),
    "Spotify.app": ("Spotify 音乐", "🟢", "ai_foreign", "海外流媒体音乐"),
    "X.app": ("X (Twitter)", "🐦", "ai_foreign", "海外社交平台，需走加速器"),
    "Ollama.app": ("Ollama 本地大模型", "🦙", "ai_foreign", "拉取海外模型库较大，注意流量"),
    "DeepSeek Harness.app": ("DeepSeek 客户端", "🐋", "domestic", "DeepSeek 国内直连可用"),
    "WorkBuddy.app": ("WorkBuddy", "🛠️", "domestic", "腾讯系 AI 开发辅助工具（国内直连可用）"),
    "CC Switch.app": ("CC Switch", "🔀", "ai_foreign", "AI 接口切换辅助工具"),
    "OBS.app": ("OBS 直播录屏", "🎥", "other", "推流直播高带宽，国内平台请走家里 Wi-Fi"),
}

KNOWN_PROCS = {
    "uv": {
        "cn_name": "uv (Python 插件自动安装工具)",
        "emoji": "🐍",
        "default_origin": "常由 Antigravity / WorkBuddy 的 AI 技能或 Python 项目自动调用",
        "desc": "用于自动下载和配置 Python 运行库与插件包",
    },
    "pip": {
        "cn_name": "pip (Python 软件包安装器)",
        "emoji": "🐍",
        "default_origin": "由 Python 项目或 AI 编程工具调用",
        "desc": "用于下载安装 Python 依赖包",
    },
    "pip3": {
        "cn_name": "pip3 (Python 软件包安装器)",
        "emoji": "🐍",
        "default_origin": "由 Python 项目或 AI 编程工具调用",
        "desc": "用于下载安装 Python 依赖包",
    },
    "curl": {
        "cn_name": "curl (后台命令行下载工具)",
        "emoji": "📥",
        "default_origin": "由后台脚本或终端任务调用",
        "desc": "后台脚本用来下载文件或模型数据的命令行下载器",
    },
    "wget": {
        "cn_name": "wget (后台命令行下载工具)",
        "emoji": "📥",
        "default_origin": "由后台脚本或终端任务调用",
        "desc": "命令行文件下载工具",
    },
    "git": {
        "cn_name": "git (代码仓库同步工具)",
        "emoji": "📦",
        "default_origin": "由开发工具 (Antigravity / Xcode / UGit) 调用",
        "desc": "用于从 GitHub 等代码仓库拉取或上传代码",
    },
    "git-remote-https": {
        "cn_name": "git (代码仓库同步工具)",
        "emoji": "📦",
        "default_origin": "由开发工具 (Antigravity / Xcode / UGit) 调用",
        "desc": "用于连接 GitHub 等远程代码库",
    },
    "node": {
        "cn_name": "Node.js (插件后台运行服务)",
        "emoji": "🟢",
        "default_origin": "常由 Antigravity / WorkBuddy 的扩展插件在后台启动",
        "desc": "AI 助手扩展插件或本地网页服务的运行引擎",
    },
    "npm": {
        "cn_name": "npm (前端组件下载器)",
        "emoji": "📦",
        "default_origin": "由 AI 编程助手或前端项目调用",
        "desc": "下载 JavaScript 插件包",
    },
    "npx": {
        "cn_name": "npx (插件快捷运行器)",
        "emoji": "📦",
        "default_origin": "常由 AI 助手 MCP 插件自动调用",
        "desc": "自动拉取并运行工具插件",
    },
    "python": {
        "cn_name": "Python 脚本程序",
        "emoji": "🐍",
        "default_origin": "本机运行的 Python 自动化脚本",
        "desc": "正在执行本地脚本网络请求",
    },
    "python3": {
        "cn_name": "Python3 脚本程序",
        "emoji": "🐍",
        "default_origin": "本机运行的 Python 自动化脚本",
        "desc": "正在执行本地脚本网络请求",
    },
    "Python": {
        "cn_name": "Python 脚本程序",
        "emoji": "🐍",
        "default_origin": "本机运行的 Python 自动化脚本",
        "desc": "正在执行本地脚本网络请求",
    },
    "brew": {
        "cn_name": "Homebrew (Mac 软件安装器)",
        "emoji": "🍺",
        "default_origin": "终端命令行软件管理器",
        "desc": "用于安装或更新 Mac 命令行工具",
    },
    "licenseDaemon": {
        "cn_name": "iLok 音频插件正版授权后台",
        "emoji": "🔐",
        "default_origin": "来源：iLok License Manager（Pro Tools / Soundtoys / UAD / Neural DSP 等插件共用）",
        "desc": "在后台联网验证你的正版音频插件授权许可（流量极小，仅几 KB）",
        "fixed_advice": ("proxy", "💡 建议：保持默认/走加速器（仅几 KB 验证正版插件授权，切 Wi-Fi 若连不上会导致音源插件报错）"),
    },
    "SonarworksASPProxy": {
        "cn_name": "SoundID 监听校准后台",
        "emoji": "🎧",
        "default_origin": "来源：SoundID Reference 声学校准软件",
        "desc": "SoundID 音频校准后台服务",
        "fixed_advice": ("wifi", "💡 建议：走家里 Wi-Fi 即可"),
    },
    "SDACollector": {
        "cn_name": "Slate 音频插件后台服务",
        "emoji": "🎛️",
        "default_origin": "来源：Complete Access Hub (Slate Digital 插件中心)",
        "desc": "音频插件后台状态检测服务",
        "fixed_advice": ("wifi", "💡 建议：平时走家里 Wi-Fi 省流量"),
    },
    "slate": {
        "cn_name": "Slate 音频插件后台服务",
        "emoji": "🎛️",
        "default_origin": "来源：Complete Access Hub (Slate Digital 插件中心)",
        "desc": "音频插件后台状态检测服务",
        "fixed_advice": ("wifi", "💡 建议：平时走家里 Wi-Fi 省流量"),
    },
    "conmon_cmm": {
        "cn_name": "Dante 虚拟声卡网络服务",
        "emoji": "🔊",
        "default_origin": "来源：Audinate Dante 音频驱动",
        "desc": "局域网音频传输后台服务",
        "fixed_advice": ("wifi", "💡 建议：走家里 Wi-Fi（局域网服务无需翻墙）"),
    },
    "Little Snitch Agent": {
        "cn_name": "Little Snitch 防火墙后台",
        "emoji": "🛡️",
        "default_origin": "来源：Little Snitch 网络防火墙软件",
        "desc": "本机防火墙规则组件",
        "fixed_advice": ("wifi", "💡 建议：走家里 Wi-Fi 即可"),
    },
}

# 网址/域名明细大白话翻译规则库（把看不懂的英文子域名翻译成一眼能懂的中文用途）
HOST_DESC_RULES = [
    # Google & Antigravity & Chrome & Gemini & YouTube
    ("daily-cloudcode-pa.googleapis.com", "Antigravity AI 编程对话核心接口（你和 AI 助手的实时通信）"),
    ("cloudcode-pa.googleapis.com", "Google AI 编程助手核心接口"),
    ("aicode.googleapis.com", "Google AI 代码智能生成与补全服务"),
    ("robinfrontend-pa.googleapis.com", "Google Gemini AI 客户端对话接口"),
    ("geminiweb-pa.clients6.google.com", "Gemini 网页版 AI 对话接口"),
    ("gemini.google.com", "Google Gemini AI 官方网站"),
    ("gemini.gstatic.com", "Gemini 网页图标与静态资源"),
    ("signaler-pa.googleapis.com", "Google 实时消息同步通道（维持 AI/网页不断线）"),
    ("signaler-pa.clients6.google.com", "Google 网页实时消息同步长连接"),
    ("push.clients6.google.com", "Google 网页实时通知推送通道"),
    ("mtalk.google.com", "Google 账号系统级后台消息推送"),
    ("safebrowsing.googleapis.com", "Chrome 浏览器危险/钓鱼网址安全保护检查"),
    ("safebrowsing.google.com", "Chrome 浏览器安全浏览防护库更新"),
    ("play.googleapis.com", "Google 客户端运行状态与组件日志同步"),
    ("play.google.com", "Google 应用与扩展商店服务"),
    ("optimizationguide-pa.googleapis.com", "Chrome 浏览器智能加速与页面优化数据"),
    ("content-autofill.googleapis.com", "Chrome 浏览器表单与密码自动填充服务"),
    ("accounts.google.", "Google 账号登录与身份安全验证"),
    ("accounts.youtube.com", "YouTube 账号登录状态同步"),
    ("imap.gmail.com", "Gmail 邮箱收信与苹果备忘录邮件同步"),
    ("mail.google.com", "Gmail 网页邮箱服务"),
    ("calendar.google.com", "Google 日历日程同步"),
    ("fonts.googleapis.com", "网页在线字体加载服务 (Google Fonts)"),
    ("fonts.gstatic.com", "网页字体文件下载源"),
    ("lh3.googleusercontent.com", "Google 账号头像与云端图片加载"),
    ("googleusercontent.com", "Google 云端图片与用户附件存储"),
    ("www.gstatic.com", "Google 网页基础脚本与静态图标资源"),
    ("gstatic.com", "Google 静态网页资源服务器"),
    ("googlevideo.com", "YouTube 视频画面与音频流传输（高带宽）"),
    ("youtube.com", "YouTube 视频网站主站"),
    ("ytimg.com", "YouTube 视频封面缩略图"),
    ("doubleclick.net", "网页广告与访问统计组件"),
    ("googleadservices.com", "Google 网页推广统计组件"),
    ("google-analytics.com", "网站访客统计分析组件"),
    ("googleapis.com", "Google 云端通用接口服务"),
    ("google.com", "Google 搜索与核心网页服务"),
    ("edgedl.me.gvt1.com", "Google 软件 (Chrome/Gemini) 自动更新安装包下载源"),
    ("gvt1.com", "Google 软件更新与安装包下载服务器"),
    ("dl.fbaipublicfiles.com", "Meta (Facebook) 开源 AI 语音/音频模型下载服务器"),
    ("r2.cloudflarestorage.com", "Cloudflare R2 海外云存储文件下载源"),
    ("releases.astral.sh", "uv (Python 工具) 官方安装包更新源"),

    # OpenAI / ChatGPT / Grok / Claude / Ollama / HuggingFace
    ("codex-cloud", "ChatGPT 云端代码执行环境接口"),
    ("ws.chatgpt.com", "ChatGPT 实时打字流式回复通道"),
    ("ab.chatgpt.com", "ChatGPT 功能配置同步接口"),
    ("chatgpt.com", "ChatGPT AI 对话主服务"),
    ("openai.com", "OpenAI 官方接口与登录服务"),
    ("oaistatic.com", "ChatGPT 界面样式与静态资源"),
    ("grok.com", "马斯克 Grok AI 网页对话服务"),
    ("anthropic.com", "Claude AI 官方接口服务"),
    ("claude.ai", "Claude AI 网页对话服务"),
    ("registry.ollama.ai", "Ollama 本地大模型文件下载源"),
    ("ollama.com", "Ollama 官方网站与模型目录"),
    ("us.aws.cdn.hf.co", "HuggingFace 托管在美国亚马逊云的大模型文件下载源（极耗流量）"),
    ("hf.co", "HuggingFace 海外 AI 模型数据下载源"),
    ("huggingface.co", "HuggingFace 全球 AI 模型开源社区主站"),
    ("hf-mirror.com", "HuggingFace 国内公益 AI 模型镜像站"),
    ("hf-mirror.net", "HuggingFace 国内 AI 模型镜像下载节点"),
    ("modelscope.cn", "阿里魔搭国内 AI 模型下载社区"),
    ("aifasthub.com", "AI 模型加速镜像站点"),

    # 开发与授权与通用云基础设施
    ("files.pythonhosted.org", "Python 官方扩展包文件下载服务器 (PyPI CDN)"),
    ("pypi.org", "Python 官方软件包索引目录 (PyPI)"),
    ("github.com", "GitHub 全球开源代码托管主站"),
    ("githubusercontent.com", "GitHub 代码附件与安装包下载源"),
    ("npmjs.org", "Node.js 前端插件官方仓库"),
    ("paceap-status.s3.amazonaws.com", "iLok 正版音频插件云端许可证验证服务器"),
    ("amazonaws.com", "亚马逊 AWS 海外云存储服务器"),
    ("challenges.cloudflare.com", "Cloudflare 网站防机器人安全验证组件"),
    ("apple-relay.cloudflare.com", "苹果安全隐私中继通道 (Cloudflare)"),
    ("cloudflare.com", "Cloudflare 全球网站加速与防护节点"),
    ("workos.com", "海外软件通用账号单点登录组件 (WorkOS)"),
    ("workos.imgix.net", "登录界面图标图片资源"),
    ("sentry.io", "软件自动错误诊断与崩溃上报服务"),
    ("suno.com", "Suno AI 音乐生成网站"),
    ("spotify.com", "Spotify 海外音乐流媒体服务"),
    ("scdn.co", "Spotify 音乐音频流与专辑封面服务器"),
    ("telegram.org", "Telegram 电报通讯服务器"),
    ("x.com", "X (原 Twitter) 社交平台"),
    ("twimg.com", "X (Twitter) 图片与视频流服务器"),

    # 苹果系统与 iCloud
    ("icloud-content.com", "苹果 iCloud 云盘文件与相册原图同步服务器"),
    ("icloud.com.cn", "苹果 iCloud 中国内地云端同步节点（云上贵州）"),
    ("icloud.com", "苹果 iCloud 云同步网关"),
    ("push.apple.com", "苹果 macOS 系统通知推送长连接"),
    ("weatherkit.apple.com", "苹果系统自带天气预报数据更新"),
    ("weather-edge.apple.com", "苹果天气实时气象数据接口"),
    ("ls.apple.com", "苹果地图与系统定位服务接口"),
    ("guzzoni.apple.com", "苹果 Siri 语音助手通信服务"),
    ("mzstatic.com", "苹果 App Store 图标与软件更新静态资源"),
    ("cdn-apple.com", "苹果 macOS 系统更新与软件安装包高速下载源"),
    ("aaplimg.com", "苹果系统时间校准与基础图像资源"),
    ("apple.com", "苹果官方系统基础服务"),

    # 国内常见互联网服务（微信、字节、B站、音乐、办公等）
    ("ixigua.com", "微信/抖音内嵌西瓜视频画面流传输（大流量视频）"),
    ("douyinvod.com", "抖音短视频画面流缓冲服务器"),
    ("douyin.com", "抖音短视频主站与消息接口"),
    ("amemv.com", "抖音内容推荐与互动接口"),
    ("doubao.com", "字节「豆包 AI」对话与语音同步接口"),
    ("feishu.cn", "飞书办公消息实时同步通道"),
    ("zijieapi.com", "字节跳动（抖音/豆包/剪映）公共后台接口"),
    ("bytegecko.com", "字节跳动客户端热更新资源包"),
    ("snssdk.com", "字节跳动客户端基础通信接口"),
    ("hdslb.com", "B站 (哔哩哔哩) 视频封面、弹幕与静态资源"),
    ("bilivideo.com", "B站 (哔哩哔哩) 高清视频流播放服务器"),
    ("biliapi.net", "B站客户端播放状态与接口"),
    ("bilibili.com", "B站 (哔哩哔哩) 主站与直播弹幕服务"),
    ("wxs.qq.com", "微信聊天图片与朋友圈媒体加载"),
    ("wxqcloud.qq.com.cn", "微信文件与小程序国内云存储"),
    ("mp.weixin.qq.com", "微信公众号文章与图文内容"),
    ("weixin.qq.com", "微信核心消息与登录同步"),
    ("weixin.com", "微信后台长连接通道"),
    ("weixinbridge.com", "微信内置网页组件状态接口"),
    ("ugit.qq.com", "腾讯 UGit 代码仓库同步服务"),
    ("workbuddy.cn", "腾讯 WorkBuddy AI 助手国内服务"),
    ("codebuddy.cn", "腾讯 CodeBuddy 代码助手国内服务"),
    ("myqcloud.com", "腾讯云国内对象存储下载节点"),
    ("tencent-cloud.net", "腾讯云国内网关服务"),
    ("tcdnos.com", "腾讯软件更新包国内高速下载节点"),
    ("qq.com", "腾讯 QQ / 微信公共基础服务"),
    ("tencent.com", "腾讯客户端状态同步接口"),
    ("music.163.com", "网易云音乐歌曲播放与歌单接口"),
    ("youdao.com", "网易有道词典查词与 OCR 翻译接口"),
    ("wps.cn", "WPS Office 云文档同步接口"),
    ("wpscdn.cn", "WPS 模板与字体资源下载"),
    ("ksord.com", "金山云办公存储节点"),
    ("baidupcs.com", "百度网盘高速文件下载服务器"),
    ("baidu.com", "百度搜索与网盘基础服务"),
    ("bdurl.net", "百度客户端连接调度服务"),
    ("alipay.com", "支付宝网页登录与安全校验"),
    ("hicloud.com", "华为云网络连通性检测接口"),
    ("todesk.com", "ToDesk 远程桌面连接调度服务器"),
    ("steampowered.com", "Steam 游戏商店页面服务"),
    ("steamcontent.com", "Steam 游戏安装包下载服务器（超大流量）"),
    ("steamstatic.com", "Steam 游戏封面与商店图片资源"),
]


def describe_host_cn(host: str, node: str = "") -> str:
    """将任意英文域名或 IP 翻译成通俗易懂的中文说明"""
    if not host:
        return "未知网络地址"
    h = host.strip().lower()

    # 纯 IPv4 地址
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", h):
        if h == "192.243.117.28":
            return "你的 Clash 机场订阅服务器地址"
        if node in ("DIRECT", "PASS"):
            return "国内服务器 IP 直连通信（软件未用域名直接连国内服务器）"
        return "海外服务器 IP 直接连接"

    for pattern, desc in HOST_DESC_RULES:
        if pattern in h:
            return desc

    if h.endswith(".cn") or ".gov." in h or ".edu.cn" in h:
        return "中国国内网站/国内云服务接口"
    if "cdn" in h or "static" in h or "assets" in h:
        return "网站图片/音视频/静态文件加速服务器 (CDN)"
    if "api." in h:
        return "软件后台数据通信接口 (API)"
    return "网站或软件网络服务节点"


APPLE_SYSTEM_PROCS = {
    "nsurlsessiond", "cloudd", "bird", "apsd", "commerce", "appstored",
    "softwareupdated", "mobileassetd", "parsecd", "com.apple.geod",
    "akd", "trustd", "timed", "CalendarAgent", "Mail", "photolibraryd",
    "cloudphotod", "itunescloudd", "AMPArtworkAgent", "AMPDeviceDiscoveryAgent",
    "AssetCache", "rapportd", "sharingd", "weatherd", "mapspushd"
}

DOMESTIC_HOG_APPS = [
    "/Applications/WeChat.app",
    "/Applications/QQ.app",
    "/Applications/DingTalk.app",
    "/Applications/TencentMeeting.app",
    "/Applications/哔哩哔哩.app",
    "/Applications/抖音.app",
    "/Applications/BaiduNetdisk.app",
    "/Applications/Thunder.app",
    "/Applications/Quark.app",
    "/Applications/NeteaseMusic.app",
    "/Applications/网易云音乐·X Studio.app",
    "/Applications/QQMusic.app",
    "/Applications/KugouMusic.app",
    "/Applications/VideoFusion-macOS.app",
    "/Applications/Qianwen.app",
    "/Applications/元宝.app",
    "/Applications/同花顺.app",
    "/Applications/拼多多商家版.app",
    "/Applications/wpsoffice.app",
    "/Applications/ToDesk.app",
    "/Applications/i4Tools.app",
    "/Applications/UGit.app",
    "/Applications/DeepSeek Harness.app",
    "/Applications/WorkBuddy.app",
]

AUDIO_MANAGER_APPS = [
    "/Applications/Splice.app",
    "/Applications/Native Access.app",
    "/Applications/Waves Central.app",
    "/Applications/Steinberg Library Manager.app",
    "/Applications/UA Connect.app",
    "/Applications/Steven Slate Audio Center.app",
    "/Applications/inMusic Software Center.app",
    "/Applications/Muse Hub.app",
    "/Applications/ADSR Sample Manager.app",
    "/Applications/Aquarius.app",
    "/Applications/Heavyocity Portal.app",
    "/Applications/Complete Access Hub.app",
    "/Applications/Tracktion Download Manager.app",
    "/Applications/Logic Pro.app",
    "/Applications/Final Cut Pro.app",
    "/Applications/Motrix.app",
    "/Applications/Downie 4.app",
    "/Applications/Folx.app",
    "/Applications/Free Download Manager.app",
]

# 所有能走国内家里 Wi-Fi 高速直连的下载服务器、软件更新源、游戏安装包 CDN、开源镜像与云存储域名
DOMESTIC_DOWNLOAD_DOMAINS = [
    # 苹果 App Store / macOS 系统更新 / Logic Pro & FCPX 音色素材包高速国内 CDN
    "cdn-apple.com",
    "mzstatic.com",
    "appldnld.apple.com",
    "swcdn.apple.com",
    "updates-http.cdn-apple.com",
    "updates.cdn-apple.com",
    "osxapps.itunes.apple.com",
    "iosapps.itunes.apple.com",
    "icloud-content.com",
    "icloud.com.cn",
    "aaplimg.com",
    "apple-cloudkit.com",
    # Steam / Epic / 常见游戏安装包国内 CDN（下载几十GB游戏纯走家里 Wi-Fi）
    "steamcontent.com",
    "dl.steam.clngaa.com",
    "st.dl.eccdnx.com",
    "st.dl.bscstorage.net",
    "st.dl.pinyuncloud.com",
    "steampipe.akamaized.net",
    "steamchina.com",
    "csgo.wmsj.cn",
    "dota2.wmsj.cn",
    # AI 模型 & Python / Node / Homebrew 国内高速镜像站
    "hf-mirror.com",
    "hf-mirror.net",
    "modelscope.cn",
    "aifasthub.com",
    "mirrors.tuna.tsinghua.edu.cn",
    "pypi.tuna.tsinghua.edu.cn",
    "mirrors.aliyun.com",
    "mirrors.cloud.tencent.com",
    "mirrors.ustc.edu.cn",
    "mirrors.bfsu.edu.cn",
    "mirrors.huaweicloud.com",
    "npmmirror.com",
    "registry.npmmirror.com",
    # 国内各大网盘、云存储、大文件下载 CDN
    "baidupcs.com",
    "pcs.baidu.com",
    "issuecdn.baidupcs.com",
    "aliyuncs.com",
    "alicdn.com",
    "tbcdn.cn",
    "myqcloud.com",
    "tencent-cloud.net",
    "tcdnos.com",
    "gtimg.cn",
    "ksord.com",
    "wpscdn.cn",
    "kscdn.cn",
    "volces.com",
    "volccdn.com",
    "bytegecko.com",
    "pstatp.com",
    "toutiaocdn.com",
    "douyinvod.com",
    "ixigua.com",
    "bilivideo.com",
    "bilivideo.cn",
    "hdslb.com",
    "126.net",
    "163.com",
    "music.126.net",
    "qiniucdn.com",
    "clouddn.com",
    "upaiyun.com",
    "sandai.net",
    "xunlei.com",
    "quark.cn",
    "uc.cn",
]

AUTOPILOT_PROTECTED_KEYS = {
    "app:/Applications/Antigravity.app",
    "app:/Applications/ChatGPT.app",
    "app:/Applications/Gemini.app",
    "app:/Applications/Telegram.app",
    "app:/Applications/X.app",
    "app:/Applications/Spotify.app",
    "app:/Applications/iLok License Manager.app",
    "app:/Applications/Steinberg Activation Manager.app",
    "proc:licenseDaemon",
    "app:/Applications/Google Chrome.app",
    "app:/Applications/Safari.app",
    "app:/Applications/Doubao.app",
    "app:/Applications/豆包浏览器.app",
    "app:/Applications/Xcode.app",
    "app:/System/Applications/Notes.app",
    "proc:antigravity",
    "proc:agy",
    "proc:codex",
    "proc:git",
    "proc:git-remote-http",
    "proc:git-remote-https",
}

NEVER_DIRECT_FOREIGN_DOMAINS = (
    "google.com", "googleapis.com", "gstatic.com", "googleusercontent.com", "gvt1.com",
    "youtube.com", "ytimg.com", "googlevideo.com", "1e100.net",
    "github.com", "githubusercontent.com", "githubassets.com",
    "chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com",
    "anthropic.com", "claude.ai", "claude.com",
    "huggingface.co", "hf.co", "ollama.com", "ollama.ai",
    "npmjs.org", "npmjs.com", "pypi.org", "pythonhosted.org", "astral.sh",
    "cloudflare.com", "cloudflarestorage.com", "amazonaws.com",
    "x.com", "twitter.com", "twimg.com", "telegram.org", "t.me",
    "spotify.com", "scdn.co", "discord.com", "discordapp.com",
    "wikipedia.org", "reddit.com", "medium.com", "stackoverflow.com",
)

SHARED_CLI_KEYS = {
    "proc:curl", "proc:wget", "proc:uv", "proc:pip", "proc:pip3",
    "proc:python", "proc:python3", "proc:Python", "proc:node", "proc:git", "proc:git-remote-https",
    "proc:aria2c", "proc:brew"
}

OUTER_APP_RE = re.compile(r"^((?:/private)?/[^,]*?\.app)(?=/Contents/|$)")
DESKTOP_PROJ_RE = re.compile(r"/Users/[^/]+/Desktop/([^/\s]+)")
MULT_RE = re.compile(r"(?:^|[^0-9a-zA-Z])(\d+(?:\.\d+)?)\s*[xX×倍](?:$|[^0-9a-zA-Z])")


WINDOWS_APPS = {
    "antigravity.exe": ("Antigravity", "✨", "ai_foreign", "AI 助手"),
    "language_server.exe": ("Antigravity 语言服务", "✨", "ai_foreign", "AI 助手后台"),
    "chatgpt.exe": ("ChatGPT", "🤖", "ai_foreign", "聊天与 Codex"),
    "codex.exe": ("Codex", "🤖", "ai_foreign", "代码助手"),
    "ollama.exe": ("Ollama", "🦙", "ai_foreign", "本地模型"),
    "chrome.exe": ("Google Chrome", "🌐", "browser", "浏览器"),
    "msedge.exe": ("Microsoft Edge", "🌐", "browser", "浏览器"),
    "firefox.exe": ("Firefox", "🌐", "browser", "浏览器"),
    "doubao.exe": ("豆包", "🤖", "browser", "推荐保持智能默认：国内网页走直连，国外网页走加速器"),
    "steam.exe": ("Steam", "🎮", "game", "游戏客户端"),
    "steamwebhelper.exe": ("Steam WebHelper", "🎮", "game", "Steam 网页后台"),
    "wechat.exe": ("微信", "💬", "domestic", "聊天和文件传输"),
    "weixin.exe": ("微信", "💬", "domestic", "聊天和文件传输"),
    "qq.exe": ("QQ", "💬", "domestic", "聊天和文件传输"),
    "baidunetdisk.exe": ("百度网盘", "📥", "domestic", "云盘与下载"),
    "thunder.exe": ("迅雷", "📥", "domestic", "下载工具"),
    "qqmusic.exe": ("QQ 音乐", "🎵", "domestic", "音乐播放器"),
    "cloudmusic.exe": ("网易云音乐", "🎵", "domestic", "音乐播放器"),
    "splice.exe": ("Splice", "🎹", "audio", "音源下载器"),
    "native access.exe": ("Native Access", "🎹", "audio", "音源管理器"),
    "ntkdaemon.exe": ("Native Access 后台", "🎹", "audio", "音源下载后台"),
    "waves central.exe": ("Waves Central", "🎹", "audio", "插件下载器"),
}
WINDOWS_DOWNLOADERS = {"curl.exe", "wget.exe", "python.exe", "pythonw.exe", "uv.exe", "pip.exe"}
WINDOWS_PROTECTED = {
    "antigravity.exe", "language_server.exe", "chatgpt.exe", "codex.exe", "chrome.exe",
    "msedge.exe", "firefox.exe", "doubao.exe", "git.exe", "git-remote-https.exe",
    "ilok license manager.exe", "steinberg activation manager.exe",
}


def windows_app_info(name):
    return WINDOWS_APPS.get(name, (name, "⚙️", "other", "Windows 进程"))


def today_key() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


class WifiDirectProber:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()
        self._network_snapshot = ()
        self._network_checked_at = None

    def _get_physical_iface(self) -> str:
        try:
            out = subprocess.check_output(["/usr/sbin/scutil", "--nwi"], timeout=1.5).decode("utf-8", errors="replace")
            for line in out.splitlines():
                if line.strip().startswith("Network interfaces:"):
                    for p in line.split(":", 1)[1].strip().split():
                        if p.startswith("en"):
                            return p
        except Exception:
            pass
        return "en0"

    def network_signature(self):
        if WINDOWS:
            now = time.monotonic()
            if self._network_checked_at is None or now - self._network_checked_at >= 8:
                self._network_snapshot = windows_support.active_network()
                self._network_checked_at = now
            return self._network_snapshot
        interface = self._get_physical_iface()
        parts = [interface]
        for command in (
            ["/usr/sbin/ipconfig", "getifaddr", interface],
            ["/usr/sbin/ipconfig", "getoption", interface, "router"],
            ["/usr/sbin/networksetup", "-getairportnetwork", interface],
        ):
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=1)
                parts.append(result.stdout.strip() if result.returncode == 0 else "")
            except (OSError, subprocess.SubprocessError):
                parts.append("")
        return tuple(parts)

    def _resolve_public_ipv4(self, domain):
        if WINDOWS:
            return windows_support.public_ipv4(domain)
        result = subprocess.run(
            ["/usr/bin/dscacheutil", "-q", "host", "-a", "name", domain],
            capture_output=True, text=True, timeout=3,
        )
        for value in re.findall(r"^ip_address: (\S+)$", result.stdout, re.M):
            try:
                address = ipaddress.IPv4Address(value)
                if address.is_global and not address.is_multicast and not address.is_reserved:
                    return str(address)
            except ValueError:
                continue
        return ""

    def probe_domain(self, domain: str) -> dict:
        domain = domain.strip().lower()
        if any(domain == fd or domain.endswith("." + fd) for fd in NEVER_DIRECT_FOREIGN_DOMAINS):
            return {"ok": False, "ms": 999, "reason": "海外核心网站/CDN，保持走加速器防网页与下载卡顿", "ts": time.time()}
        with self.lock:
            cached = self.cache.get(domain)
            if cached and (time.time() - cached["ts"] < 1800):
                return cached

        if not public_domain(domain):
            return {"ok": False, "ms": -1, "reason": "仅探测有效的公网域名", "ts": time.time()}

        t0 = time.time()
        try:
            if WINDOWS:
                network = self.network_signature()
                if not network:
                    raise OSError("no active physical IPv4 adapter")
                if_idx = network[0]
            else:
                if_idx = socket.if_nametoindex(self._get_physical_iface())
            ip = self._resolve_public_ipv4(domain)
            if not ip:
                res = {"ok": False, "ms": -1, "reason": "家里Wi-Fi无法解析该域名", "ts": time.time()}
            else:
                t_conn = time.time()
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw_sock:
                    raw_sock.settimeout(1.5)
                    if WINDOWS:
                        raw_sock.setsockopt(
                            socket.IPPROTO_IP, windows_support.IP_UNICAST_IF, struct.pack("!I", if_idx),
                        )
                    else:
                        raw_sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, struct.pack("I", if_idx))
                    with ssl.create_default_context().wrap_socket(raw_sock, server_hostname=domain) as tls:
                        tls.connect((ip, 443))
                ms = int((time.time() - t_conn) * 1000)
                if ms <= FAST_WIFI_THRESHOLD_MS:
                    res = {"ok": True, "ms": ms, "reason": f"实测家里Wi-Fi直连流畅 ({ms}ms)", "ts": time.time()}
                else:
                    res = {"ok": False, "ms": ms, "reason": f"家里Wi-Fi跨洋偏慢 ({ms}ms)，保持走加速器防卡顿", "ts": time.time()}
        except Exception as e:
            ms = int((time.time() - t0) * 1000)
            ename = type(e).__name__
            if "Reset" in ename or "SSLError" in ename or "Certificate" in ename:
                reason = "家里Wi-Fi被阻断，必须走加速器"
            else:
                reason = "家里Wi-Fi连接超时，保持走加速器"
            res = {"ok": False, "ms": ms, "reason": reason, "ts": time.time()}

        with self.lock:
            self.cache[domain] = res
        return res


class ProcessOriginTracer:
    def __init__(self):
        self.last_scan = 0.0
        self.origin_by_comm = {}

    def refresh_if_needed(self):
        if WINDOWS:
            return
        now = time.time()
        if now - self.last_scan < 4.0:
            return
        self.last_scan = now
        try:
            out = subprocess.check_output(
                ["ps", "-axo", "pid=,ppid=,command="], timeout=2.0
            ).decode("utf-8", errors="replace")
        except Exception:
            return

        procs = {}
        for line in out.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) < 3:
                continue
            try:
                procs[int(parts[0])] = (int(parts[1]), parts[2])
            except ValueError:
                continue

        discovered = {}
        for pid, (ppid, cmd) in procs.items():
            first_tok = cmd.split()[0] if cmd else ""
            base = os.path.basename(first_tok)
            if not base or base in ("launchd", "zsh", "bash", "sh", "login"):
                continue

            parent_apps = []
            proj_names = []
            hidden_owners = []

            cur = pid
            visited = set()
            for _ in range(10):
                if cur not in procs or cur in visited or cur <= 1:
                    break
                visited.add(cur)
                p_ppid, p_cmd = procs[cur]

                m_proj = DESKTOP_PROJ_RE.search(p_cmd)
                if m_proj:
                    pname = m_proj.group(1)
                    if not pname.endswith(".app") and pname not in proj_names:
                        proj_names.append(pname)

                if "/.workbuddy/" in p_cmd and "WorkBuddy" not in hidden_owners:
                    hidden_owners.append("WorkBuddy")
                if "/Complete Access Hub/" in p_cmd and "Complete Access Hub" not in hidden_owners:
                    hidden_owners.append("Slate Complete Access Hub")
                if "/Universal Audio/" in p_cmd and "Universal Audio" not in hidden_owners:
                    hidden_owners.append("Universal Audio 声卡驱动")

                p_first = p_cmd.split()[0] if p_cmd else ""
                m_app = OUTER_APP_RE.match(p_first)
                if m_app and cur != pid:
                    bname = os.path.basename(m_app.group(1))
                    cn_app = KNOWN_APPS.get(bname, (bname[:-4],))[0]
                    if cn_app not in parent_apps:
                        parent_apps.append(cn_app)

                cur = p_ppid

            pieces = []
            if parent_apps:
                pieces.append(f"由「{parent_apps[0]}」启动")
            elif hidden_owners:
                pieces.append(f"属于「{hidden_owners[0]}」组件")
            if proj_names:
                pieces.append(f"桌面项目「{proj_names[0]}」正在调用")

            if pieces:
                discovered[base] = " · ".join(pieces)

        self.origin_by_comm.update(discovered)

    def get_origin(self, proc_name: str, proc_path: str = "") -> str:
        self.refresh_if_needed()
        if proc_name in self.origin_by_comm:
            return f"来源：{self.origin_by_comm[proc_name]}"
        if "/.workbuddy/" in proc_path:
            return "来源：WorkBuddy 内置后台组件"
        if "/Complete Access Hub/" in proc_path:
            return "来源：Complete Access Hub (Slate 音频插件中心)"
        if "/Universal Audio/" in proc_path:
            return "来源：Universal Audio (UAD 声卡/插件软件)"
        if "/Waves/" in proc_path:
            return "来源：Waves 音频插件组件"
        if "/Little Snitch/" in proc_path:
            return "来源：Little Snitch 防火墙"
        if proc_name in KNOWN_PROCS:
            raw_org = KNOWN_PROCS[proc_name]["default_origin"]
            return raw_org if raw_org.startswith("来源：") else f"来源：{raw_org}"
        return ""


def compute_smart_advice(key: str, category: str, proc_name: str, hosts_dict: dict):
    if proc_name in KNOWN_PROCS and "fixed_advice" in KNOWN_PROCS[proc_name]:
        return KNOWN_PROCS[proc_name]["fixed_advice"]

    if key == "app:/Applications/Antigravity.app" or key == "legacy:google_ai":
        return ("proxy", "💡 建议：保持走加速器（当前 AI 助手连接 Google 服务器所需，切 Wi-Fi 会断连）")

    if category == "browser":
        return ("auto", "💡 建议：保持「智能默认」（看国内视频自动走 Wi-Fi，看 Google/YouTube 自动走加速器）")

    if category == "domestic":
        return ("wifi", "💡 建议：走家里 Wi-Fi（国内软件直连最快，完全不消耗 Clash 流量）")

    if category == "audio":
        return ("wifi", "💡 建议：平时走家里 Wi-Fi（防几十 GB 音色库偷跑流量；仅登录账号刷不出时临时切加速器）")

    if key == "app:/Applications/Steam.app" or category == "game":
        return ("wifi", "💡 建议：下载更新游戏选「家里 Wi-Fi」满速省流；逛 Steam 商店/社区打不开时再切「走加速器」")

    if key == "sys:apple":
        return ("wifi", "💡 建议：走家里 Wi-Fi（苹果 iCloud 与系统更新在国内有高速直连服务器，省下大量套餐）")

    if key == "app:/System/Applications/Notes.app":
        if any("gmail" in h or "google" in h for h in hosts_dict):
            return ("auto", "💡 建议：保持智能默认（检测到备忘录绑定了 Gmail 账号，需少量流量同步笔记）")
        return ("wifi", "💡 建议：走家里 Wi-Fi")

    if category == "system":
        return ("wifi", "💡 建议：走家里 Wi-Fi（系统自带组件国内直连即可）")

    host_names = list(hosts_dict.keys())
    has_pypi = any("pypi.org" in h or "pythonhosted.org" in h for h in host_names)
    has_github = any("github" in h or "githubusercontent" in h for h in host_names)
    has_hf_us = any("hf.co" in h or "huggingface.co" in h for h in host_names)
    has_hf_cn = any("hf-mirror" in h or "modelscope" in h for h in host_names)
    has_foreign_ai = any(x in h for h in host_names for x in ("openai.com", "chatgpt.com", "googleapis.com", "anthropic.com", "ollama.com", "ollama.ai"))
    all_cn = bool(host_names) and all(
        h.endswith(".cn") or any(k in h for k in ("qq.com", "baidu", "aliyun", "doubao", "douyin", "bilibili", "163.com", "youdao"))
        for h in host_names
    )

    if has_hf_us:
        return (
            "warn",
            "💡 建议：正在下载大型 AI 模型！开启上方「全自动智能托管」可自动实测你家 Wi-Fi 能否免费直连该下载源",
        )
    if has_pypi:
        return (
            "auto",
            "💡 建议：保持「智能默认」或「走加速器」（从海外 Python 官方库下载插件，直连偏慢易卡住）",
        )
    if has_github:
        return ("proxy", "💡 建议：走加速器（正在连接 GitHub 代码库，国内 Wi-Fi 直连极易超时报错）")
    if has_hf_cn or all_cn:
        return ("wifi", "💡 建议：走家里 Wi-Fi（连接的全部是国内服务器/国内镜像源，无需消耗加速器流量）")
    if has_foreign_ai or category == "ai_foreign":
        return ("proxy", "💡 建议：走加速器（连接的是海外 AI / 外网服务器，国内 Wi-Fi 无法直接访问）")

    return ("auto", "💡 建议：拿不准时保持「智能默认」，或打开上方「全自动智能托管」帮你实测决定")


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path: str, timeout: float = 4.0):
        super().__init__("localhost", timeout=timeout)
        self.sock_path = sock_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.sock_path)


class MihomoClient:
    def __init__(self):
        self.cached_sock = None
        self.cached_tcp = None

    def _discover(self):
        if CONTROLLER_SOCKET:
            candidates = [str(CONTROLLER_SOCKET)]
        elif not WINDOWS and not CONTROLLER_PORT:
            uid = os.getuid()
            candidates = [
                f"/var/run/clash-verge-service/users/{uid}/verge-mihomo.sock",
                os.path.join(tempfile.gettempdir(), "verge-mihomo.sock"),
                "/tmp/verge/verge-mihomo.sock",
            ]
        else:
            candidates = []
        for sp in candidates:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(1.0)
                    sock.connect(sp)
                self.cached_sock = sp
                return
            except OSError:
                continue
        if CONTROLLER_SOCKET:
            return

        for filename in ("clash-verge.yaml", "config.yaml"):
            try:
                text = (CV_DIR / filename).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                continue
            configured = re.search(
                r"(?m)^external-controller:[ \t]*['\"]?((?:127\.0\.0\.1|localhost|0\.0\.0\.0)?):(\d{1,5})\b",
                text,
            )
            if not configured:
                continue
            port = int(configured[2])
            if not 0 < port < 65536 or (CONTROLLER_PORT and port != CONTROLLER_PORT):
                continue
            secret = re.search(r"(?m)^secret:[ \t]*([^\r\n]*)", text)
            value = secret[1].strip() if secret else ""
            try:
                if value.startswith('"'):
                    value = json.JSONDecoder().raw_decode(value)[0]
                elif value.startswith("'"):
                    match = re.match(r"'((?:[^']|'')*)'", value)
                    if not match:
                        continue
                    value = match[1].replace("''", "'")
                else:
                    value = re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()
                    if value in ("null", "~") or value.startswith("#"):
                        value = ""
                if not isinstance(value, str) or not value.isascii() or any(ord(c) < 32 for c in value):
                    continue
            except ValueError:
                continue
            self.cached_tcp = ("127.0.0.1", port, value)
            return

    def request(self, method: str, path: str, body=None, timeout: float = 5.0):
        if not self.cached_sock and not self.cached_tcp:
            self._discover()

        for attempt in range(2):
            try:
                headers = {}
                payload = None
                if body is not None:
                    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"

                if self.cached_sock:
                    conn = UnixHTTPConnection(self.cached_sock, timeout=timeout)
                elif self.cached_tcp:
                    h, p, sec = self.cached_tcp
                    conn = http.client.HTTPConnection(h, p, timeout=timeout)
                    if sec:
                        headers["Authorization"] = f"Bearer {sec}"
                else:
                    return 0, None

                try:
                    conn.request(method, path, body=payload, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read().decode("utf-8", errors="replace")
                    status = resp.status
                finally:
                    conn.close()
                data = json.loads(raw) if raw.strip().startswith(("{", "[")) else raw
                if status == 401 and attempt == 0 and self.cached_tcp:
                    self.cached_tcp = None
                    self._discover()
                    continue
                return status, data
            except Exception:
                self.cached_sock = None
                self.cached_tcp = None
                if attempt == 0:
                    self._discover()
        return 0, None


def parse_node_multiplier(node_name: str) -> float:
    if not node_name or node_name in ("DIRECT", "REJECT", "PASS"):
        return 0.0
    m = MULT_RE.search(node_name)
    if m:
        try:
            val = float(m.group(1))
            if 0.0 <= val <= 20.0:
                return val
        except ValueError:
            pass
    return 1.0


def escape_path_for_mihomo_regex(app_path: str) -> str:
    name = os.path.basename(app_path.rstrip("/"))
    safe_name = re.sub(r"([.+?^${}()|\[\]\\])", r"\\\1", name)
    safe_name = safe_name.replace(",", ".")
    return f"/{safe_name}/"


def public_domain(value):
    return (
        isinstance(value, str) and len(value) <= 253
        and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}", value, re.I)
        and not value.lower().endswith((".local", ".localhost", ".internal", ".test", ".invalid", ".example", ".lan", ".home", ".onion", ".arpa"))
    )


def write_local_json(path, value):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(value, out, ensure_ascii=False, indent=2)
            out.flush()
            temporary.replace(path)
        finally:
            if temporary.exists():
                temporary.unlink()


class SmartControllerEngine:
    def __init__(self):
        self.lock = threading.RLock()
        self.mihomo = MihomoClient()
        self.origin_tracer = ProcessOriginTracer()
        self.prober = WifiDirectProber()
        self.traffic_alert_windows = {}
        self.traffic_alerts = []
        self.alert_sampling_ready = False
        self.installed_apps = {}
        self.settings = self._load_settings()
        self.stats, self.daily_totals, self.seen_conns, self.since_ts = self._load_stats()
        self._notification = None

        self.connected = False
        self.mihomo_version = ""
        self.tun_enabled = False
        self.clash_mode = "rule"
        self.main_proxy_group = "PROXY"
        self.proxy_groups = []
        self.clash_speed_dl = 0.0
        self.clash_speed_ul = 0.0
        self.wifi_speed_dl = 0.0
        self.wifi_speed_ul = 0.0
        self.active_counts = {}
        self.item_speeds = {}
        self._last_poll_ts = 0.0
        self._last_rule_verify_ts = 0.0
        self.rules_error = ""
        self.node_health = {}
        self.node_failure_key = None
        self.node_failures = 0
        self.node_next_search = 0
        self._source_revision = None
        self._poll_lock = threading.Lock()
        self._autopilot_lock = threading.Lock()
        self._probed_network = None
        self._save_counter = 0

        self.throttle_proxy = bandwidth_limiter.LocalThrottleProxy(
            get_physical_iface=self._get_physical_iface_for_throttle
        )
        self._wifi_link_info = {}
        self._wifi_link_checked_at = 0.0
        self._gateway_rtt_ms = None
        self._gateway_lost = False
        self._media_active = False
        self._media_labels = []
        self._media_last_seen_ts = 0.0
        self._throttle_pct = 100
        self._throttle_limit_mbs = 0.0
        self._throttle_reason = "未开启限速"
        if self.settings.get("throttle", {}).get("enabled"):
            try:
                self.throttle_proxy.start()
            except OSError:
                pass

        self.scan_installed_apps()
        self._refresh_existing_stats_labels()

    def _load_settings(self) -> dict:
        default = {
            "autopilot_enabled": False,
            "presets": {
                "fallback_direct": False,
                "apple_direct": False,
                "domestic_hogs_direct": False,
                "audio_managers_direct": False,
                "model_mirrors_direct": False,
                "large_traffic_alerts": True,
                "automatic_node_failover": False,
            },
            "app_policies": {},
            "auto_policies": {},
            "auto_domains": {},
            "auto_blacklist": [],
            "autopilot_logs": [],
            "custom_domains": [],
            "last_injected_rules": [],
            "routing_enabled": False,
            "throttle": {
                "enabled": False,
                "mode": "auto",
                "isp_max_mbs": 0.0,
                "manual_limit_mbs": 10.0,
                "auto_include_downloaders": True,
                "apps": {},
            },
        }
        if SETTINGS_FILE.exists():
            try:
                loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                for k, v in default.items():
                    if k not in loaded:
                        loaded[k] = v
                for pk, pv in default["presets"].items():
                    if pk not in loaded["presets"]:
                        loaded["presets"][pk] = pv
                if not isinstance(loaded.get("throttle"), dict):
                    loaded["throttle"] = dict(default["throttle"])
                else:
                    for tk, tv in default["throttle"].items():
                        if tk not in loaded["throttle"]:
                            loaded["throttle"][tk] = tv
                    if not isinstance(loaded["throttle"].get("apps"), dict):
                        loaded["throttle"]["apps"] = {}
                # 自动清洗旧版本中被误判为 DIRECT 的海外核心域名与内置浏览器，防止网页/海外下载卡顿
                auto_doms = loaded.get("auto_domains", {})
                if isinstance(auto_doms, dict):
                    for dom in list(auto_doms.keys()):
                        if isinstance(auto_doms[dom], dict) and auto_doms[dom].get("policy") == "DIRECT":
                            if any(dom == fd or dom.endswith("." + fd) for fd in NEVER_DIRECT_FOREIGN_DOMAINS):
                                auto_doms.pop(dom, None)
                auto_pols = loaded.get("auto_policies", {})
                if isinstance(auto_pols, dict):
                    for k in list(auto_pols.keys()):
                        if k in AUTOPILOT_PROTECTED_KEYS:
                            auto_pols.pop(k, None)
                return loaded
            except Exception:
                pass
        return default

    def _save_settings(self):
        write_local_json(SETTINGS_FILE, self.settings)

    def _load_stats(self):
        if STATS_FILE.exists():
            try:
                raw = json.loads(STATS_FILE.read_text(encoding="utf-8"))
                stats = raw.get("stats", {})
                seen = raw.get("seen_conns", {})
                since_ts = raw.get("since_ts", time.time())
                daily = raw.get("daily_totals")
                tkey = today_key()
                since_day = time.strftime("%Y-%m-%d", time.localtime(since_ts))

                # 平滑迁移：如果之前还没有按天账本，且统计起点就是今天，则把已有累计自动归入今日流量！
                if not isinstance(daily, dict):
                    daily = {}
                    if since_day == tkey and stats:
                        daily[tkey] = {
                            "clash_dl": sum(v.get("clash_dl", 0) for v in stats.values()),
                            "clash_ul": sum(v.get("clash_ul", 0) for v in stats.values()),
                            "clash_billed": sum(v.get("clash_billed", 0) for v in stats.values()),
                            "wifi_dl": sum(v.get("wifi_dl", 0) for v in stats.values()),
                            "wifi_ul": sum(v.get("wifi_ul", 0) for v in stats.values()),
                        }
                        for v in stats.values():
                            v.setdefault("daily", {})[tkey] = {
                                "cdl": v.get("clash_dl", 0),
                                "cul": v.get("clash_ul", 0),
                                "cb": v.get("clash_billed", 0),
                                "wdl": v.get("wifi_dl", 0),
                                "wul": v.get("wifi_ul", 0),
                            }
                return stats, daily, seen, since_ts
            except Exception:
                pass
        return {}, {}, {}, time.time()

    def _save_stats(self):
        with self.lock:
            # Keep last 60 days in daily_totals and last 14 days in per-app daily
            sorted_days = sorted(self.daily_totals.keys())[-60:]
            self.daily_totals = {d: self.daily_totals[d] for d in sorted_days}
            keep_app_days = set(sorted_days[-14:])
            for v in self.stats.values():
                if "daily" in v and isinstance(v["daily"], dict):
                    v["daily"] = {d: dv for d, dv in v["daily"].items() if d in keep_app_days}

            payload = {
                "since_ts": self.since_ts,
                "daily_totals": self.daily_totals,
                "stats": self.stats,
                "seen_conns": self.seen_conns,
            }
            write_local_json(STATS_FILE, payload)

    def _log_autopilot(self, target_id: str, title: str, decision: str, reason: str):
        logs = self.settings.setdefault("autopilot_logs", [])
        logs = [lg for lg in logs if lg.get("target_id") != target_id]
        logs.insert(0, {
            "target_id": target_id,
            "title": title,
            "decision": decision,
            "reason": reason,
            "ts": int(time.time()),
        })
        self.settings["autopilot_logs"] = logs[:30]

    @staticmethod
    def is_proxy_node(item):
        kind = str(item.get("type", "")).lower()
        return bool(kind) and "all" not in item and kind not in (
            "direct", "reject", "rejectdrop", "pass", "compatible", "dns",
        )

    def monitored_node(self, proxies, group):
        """Resolve the selected strategy and its current leaf without changing either."""
        selector = proxies.get(group, {})
        if selector.get("type") != "Selector":
            return "", ""
        selected = selector.get("now") or ""
        leaf = selected
        seen = {group}
        while leaf and leaf not in seen:
            seen.add(leaf)
            item = proxies.get(leaf, {})
            if not item:
                return selected, ""
            if "all" not in item:
                return selected, leaf if self.is_proxy_node(item) else ""
            leaf = item.get("now") or ""
        return selected, ""

    def probe_node(self, name):
        """Return a delay on success, zero on confirmed failure, or None on API errors."""
        encoded = urllib.parse.quote(name, safe="")
        failures = 0
        for url in NODE_CHECK_URLS:
            query = urllib.parse.urlencode({"url": url, "timeout": 4500, "expected": 204})
            status, result = self.mihomo.request("GET", f"/proxies/{encoded}/delay?{query}", timeout=6)
            delay = result.get("delay") if isinstance(result, dict) else None
            if status == 200 and type(delay) is int and 0 < delay < 65535:
                return delay
            if status in (408, 500, 502, 503, 504) or (status == 200 and delay in (0, 65535)):
                failures += 1
        return 0 if failures == len(NODE_CHECK_URLS) else None

    def try_preferred_nodes(self, proxies, group, current):
        raw_all = proxies.get(group, {}).get("all", [])
        members = [
            name for name in raw_all
            if name != current and self.is_proxy_node(proxies.get(name, {}))
        ]
        # Also support groups whose entries are regional sub-selectors (e.g. "AI", "Google", "兜底分流")
        subgroup_map = {}
        if not members:
            for name in raw_all:
                if name == current:
                    continue
                item = proxies.get(name, {})
                if item.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance"):
                    _, leaf = self.monitored_node(proxies, name)
                    if leaf and leaf != current:
                        subgroup_map[name] = leaf
            members = list(subgroup_map.keys())

        best_overall = ("", 0, "")
        for region, pattern in PREFERRED_NODE_REGIONS:
            candidates = [name for name in members if pattern.search(unicodedata.normalize("NFKC", name))]
            if not candidates:
                continue
            probe_targets = [subgroup_map.get(c, c) for c in candidates]
            with ThreadPoolExecutor(max_workers=min(4, len(probe_targets))) as executor:
                delays = list(executor.map(self.probe_node, probe_targets))
            ready = [(cand, delay) for cand, delay in zip(candidates, delays) if delay]
            if ready:
                name, delay = min(ready, key=lambda item: (parse_node_multiplier(item[0]), item[1]))
                if delay < 320:
                    return name, delay, region
                if not best_overall[0] or delay < best_overall[1]:
                    best_overall = (name, delay, region)
        return best_overall

    def _check_single_group_health(self, proxies, mode, group, update_primary_health=False):
        selected, active = self.monitored_node(proxies, group)
        if not active:
            if update_primary_health:
                with self.lock:
                    self.node_health = {"status": "inactive", "group": group, "selected": selected}
            return

        delay = self.probe_node(active)
        is_dead = (delay == 0)
        is_slow = (isinstance(delay, int) and delay >= 450)
        now = time.monotonic()

        with self.lock:
            if not self.settings["presets"].get("automatic_node_failover"):
                return
            slow_map = getattr(self, "_group_fail_counts", None)
            if slow_map is None:
                slow_map = {}
                self._group_fail_counts = slow_map
            next_map = getattr(self, "_group_next_search", None)
            if next_map is None:
                next_map = {}
                self._group_next_search = next_map

            prev_sel, prev_cnt = slow_map.get(group, ("", 0))
            if prev_sel != selected:
                prev_cnt = 0
            cnt = (prev_cnt + 1) if (is_dead or is_slow) else 0
            slow_map[group] = (selected, cnt)

            if update_primary_health:
                self.node_failure_key = (group, selected)
                self.node_failures = cnt
                self.node_health = {
                    "status": "healthy" if (delay and not is_slow) else ("unavailable" if delay is None else "unhealthy"),
                    "group": group, "node": active, "selected": selected,
                    "delay": delay, "failures": cnt, "checked_at": time.time(),
                    "last_switch": self.node_health.get("last_switch"),
                }

            need_cnt = NODE_FAILURE_LIMIT if is_dead else 2
            if cnt < need_cnt or now < next_map.get(group, 0):
                return
            next_map[group] = now + NODE_RETRY_SEARCH_SECONDS
            if update_primary_health:
                self.node_health["status"] = "searching"

        candidate, new_delay, region = self.try_preferred_nodes(proxies, group, active)
        if not candidate:
            if update_primary_health:
                with self.lock:
                    self.node_health["status"] = "no_candidate"
            return
        # When switching due to slowness (not dead), require a meaningful speedup to avoid flapping
        if not is_dead and not (new_delay < 380 and new_delay <= delay - 120):
            return

        with self.lock:
            if not self.settings["presets"].get("automatic_node_failover") or self.clash_mode != mode:
                return
            status, latest_data = self.mihomo.request("GET", "/proxies", timeout=3)
            if status != 200 or not isinstance(latest_data, dict):
                return
            latest = latest_data.get("proxies") or {}
            if (self.monitored_node(latest, group) != (selected, active)
                    or candidate not in latest.get(group, {}).get("all", [])):
                return
            switched = self.execute_quick_fix({"type": "switch_group_node", "group": group, "node": candidate})
            if not switched:
                return
            self._group_fail_counts[group] = (candidate, 0)
            self._group_next_search[group] = 0
            reason_txt = (
                f"原节点 {active} 超时不可用，已自动切换至 {candidate}（{new_delay}ms）"
                if is_dead else
                f"原节点 {active} 较慢（{delay}ms），已自动切换至更快的 {candidate}（{new_delay}ms）"
            )
            self._log_autopilot(f"node:{group}", f"节点分组 {group}", "PROXY", reason_txt)
            self._save_settings()
            if update_primary_health:
                self.node_failure_key = (group, candidate)
                self.node_failures = 0
                self.node_next_search = 0
                self.node_health.update(
                    status="healthy", node=candidate, selected=candidate, delay=new_delay, failures=0,
                    checked_at=time.time(), last_switch={"from": active, "to": candidate, "region": region},
                )

    def run_node_health_check(self):
        with self.lock:
            if not self.settings["presets"].get("automatic_node_failover"):
                return
            if not self.connected:
                self.node_failure_key = None
                self.node_health = {"status": "unavailable"}
                return
            mode = self.clash_mode
            primary_group = "GLOBAL" if mode == "global" else self.main_proxy_group
            if mode not in ("global", "rule"):
                self.node_failure_key = None
                self.node_health = {"status": "inactive"}
                return

        status, data = self.mihomo.request("GET", "/proxies", timeout=3)
        if status != 200 or not isinstance(data, dict):
            with self.lock:
                self.node_failure_key = None
                self.node_health = {"status": "unavailable", "group": primary_group}
            return
        proxies = data.get("proxies") or {}

        groups_to_check = [primary_group]
        if mode == "rule":
            for extra in ("AI", "Google", "兜底分流", "国际媒体", "YouTube"):
                if extra not in groups_to_check and proxies.get(extra, {}).get("type") == "Selector":
                    groups_to_check.append(extra)

        for idx, grp in enumerate(groups_to_check):
            self._check_single_group_health(proxies, mode, grp, update_primary_health=(idx == 0))

    def run_autopilot_cycle(self):
        if not self._autopilot_lock.acquire(blocking=False):
            return
        try:
            self._run_autopilot_cycle()
        finally:
            self._autopilot_lock.release()

    def _run_autopilot_cycle(self):
        with self.lock:
            if not self.settings.get("autopilot_enabled") or not self.connected:
                return
        network = self.prober.network_signature()
        with self.lock:
            if not self.settings.get("autopilot_enabled") or not self.connected:
                return
            changed = network != self._probed_network
            if changed:
                self._probed_network = network
                self.prober.cache.clear()
                self.settings["auto_domains"].clear()
                self.settings["auto_policies"].clear()
                # Remove stale decisions from the live overlay before probing the new network.
                self.apply_to_clash_verge()
            stats_copy = json.loads(json.dumps(self.stats))
            manual_map = dict(self.settings.get("app_policies", {}))
            auto_doms = dict(self.settings.get("auto_domains", {}))
            blacklist = set(self.settings.get("auto_blacklist", []))

        changed = False

        browser_protected_suffixes = (
            "google.com", "googleapis.com", "googlevideo.com", "gstatic.com", "googleusercontent.com",
            "youtube.com", "youtu.be", "ytimg.com", "openai.com", "chatgpt.com", "oaistatic.com",
            "anthropic.com", "claude.ai", "github.com", "githubusercontent.com", "x.com", "twitter.com",
            "twimg.com", "reddit.com", "spotify.com", "scdn.co", "cloudflare.com", "discord.com",
            "telegram.org", "t.me", "wikipedia.org",
        )

        for key, entry in stats_copy.items():
            if not entry.get("can_route"):
                continue
            if key in manual_map or f"key:{key}" in blacklist:
                continue
            is_browser = entry.get("category") == "browser"
            if (not is_browser) and (key in AUTOPILOT_PROTECTED_KEYS or (
                WINDOWS and key.startswith("proc:") and key[5:] in WINDOWS_PROTECTED
            )):
                continue

            name = entry.get("name", key)
            c_bytes = entry.get("clash_dl", 0) + entry.get("clash_ul", 0)
            min_host_bytes = 8 * 1024 * 1024 if is_browser else 48 * 1024

            if c_bytes >= min_host_bytes:
                hosts = entry.get("hosts") or {}
                clash_hosts = sorted(
                    [(h, hv.get("c", 0)) for h, hv in hosts.items() if hv.get("c", 0) >= min_host_bytes],
                    key=lambda kv: kv[1],
                    reverse=True,
                )

                if (is_browser or key in SHARED_CLI_KEYS or key.startswith("dom:") or entry.get("category") == "audio"
                        or (WINDOWS and key.startswith("proc:") and key[5:] in WINDOWS_DOWNLOADERS)):
                    for h_dom, _h_bytes in clash_hosts[:3]:
                        if not h_dom or "." not in h_dom or re.match(r"^\d+\.\d+\.\d+\.\d+$", h_dom):
                            continue
                        if is_browser and any(h_dom == s or h_dom.endswith("." + s) for s in browser_protected_suffixes):
                            continue
                        if (f"dom:{h_dom}" in blacklist or h_dom in auto_doms
                                or not public_domain(h_dom)):
                            continue
                        probe = self.prober.probe_domain(h_dom)
                        pol = "DIRECT" if probe["ok"] else "PROXY"
                        with self.lock:
                            if not self.settings.get("autopilot_enabled"):
                                return
                            self.settings["auto_domains"][h_dom] = {
                                "policy": pol,
                                "reason": probe["reason"],
                                "ts": time.time(),
                                "owner": name,
                            }
                            if pol == "DIRECT":
                                self._log_autopilot(
                                    f"dom:{h_dom}",
                                    f"{name} 访问的 {h_dom}",
                                    "DIRECT",
                                    f"{probe['reason']} → 已自动切至 🏠 家里Wi-Fi 免费下载",
                                )
                                changed = True
                            else:
                                self._log_autopilot(
                                    f"dom:{h_dom}", f"{name} 访问的 {h_dom}", "PROXY",
                                    f"{probe['reason']}，沿用原有规则",
                                )
                                self._save_settings()

        if changed:
            self.apply_to_clash_verge()

    def _verify_and_heal_active_rules(self):
        with self.lock:
            if not self.connected or not self.settings.get("routing_enabled"):
                return
            now = time.monotonic()
            if now - self._last_rule_verify_ts < 12:
                return
            self._last_rule_verify_ts = now
            try:
                revision = (CV_DIR / "clash-verge.yaml").stat().st_mtime_ns
            except OSError:
                return
            if revision != self._source_revision:
                self.apply_to_clash_verge()
                return
            if (self.settings.get("throttle") or {}).get("enabled"):
                live_port = getattr(self.throttle_proxy, "port", 0)
                if not live_port or getattr(self, "_applied_throttle_port", 0) != live_port:
                    self.apply_to_clash_verge()
                    return
            status, response = self.mihomo.request("GET", "/rules", timeout=3)
            if status != 200 or not isinstance(response, dict):
                return
            live = response.get("rules") or []
            expected = self.settings.get("last_injected_rules") or []
            normalized = [
                (re.sub(r"[^a-z0-9]", "", r.get("type", "").lower()), r.get("payload"), r.get("proxy"))
                for r in live[:len(expected)]
            ]
            wanted = [
                (re.sub(r"[^a-z0-9]", "", rt.lower()), payload, proxy)
                for rt, payload, proxy in (r.split(",", 2) for r in expected)
            ]
            catchall = next((r for r in live if r.get("type") == "Match"), {})
            if normalized != wanted or (
                self.settings["presets"].get("fallback_direct") and catchall.get("proxy") != "DIRECT"
            ):
                self.apply_to_clash_verge()

    def undo_autopilot_item(self, target_id: str):
        with self.lock:
            bl = self.settings.setdefault("auto_blacklist", [])
            if target_id not in bl:
                bl.append(target_id)
            if target_id.startswith("key:"):
                k = target_id[4:]
                self.settings.get("auto_policies", {}).pop(k, None)
            elif target_id.startswith("dom:"):
                d = target_id[4:]
                self.settings.get("auto_domains", {}).pop(d, None)
            self.settings["autopilot_logs"] = [
                lg for lg in self.settings.get("autopilot_logs", []) if lg.get("target_id") != target_id
            ]
        self.apply_to_clash_verge()

    def _refresh_existing_stats_labels(self):
        self.origin_tracer.refresh_if_needed()
        with self.lock:
            for key, entry in list(self.stats.items()):
                if key.startswith("proc:"):
                    pname = key[5:]
                    raw_sub = entry.get("raw_path") or entry.get("subtitle") or ""
                    m_app = OUTER_APP_RE.match(raw_sub)
                    if m_app and not raw_sub.startswith("/Library/PrivilegedHelperTools/"):
                        bname = os.path.basename(m_app.group(1))
                        if bname in KNOWN_APPS:
                            cn, em, cat, sub = KNOWN_APPS[bname]
                            entry["name"] = cn
                            entry["emoji"] = em
                            entry["category"] = cat
                            entry["origin"] = f"来源：应用程序 {bname}"
                            entry["subtitle"] = sub
                            continue

                    origin = self.origin_tracer.get_origin(pname, raw_sub)
                    if origin:
                        entry["origin"] = origin
                    if pname in KNOWN_PROCS:
                        kp = KNOWN_PROCS[pname]
                        entry["name"] = kp["cn_name"]
                        entry["emoji"] = kp["emoji"]
                        entry["subtitle"] = kp["desc"]
                elif key.startswith("app:"):
                    bname = os.path.basename(key[4:])
                    if bname in KNOWN_APPS:
                        cn, em, cat, sub = KNOWN_APPS[bname]
                        entry["name"] = cn
                        entry["emoji"] = em
                        entry["category"] = cat
                        entry["subtitle"] = sub

    def scan_installed_apps(self):
        if WINDOWS:
            processes = windows_support.running_processes()
            with self.lock:
                processes.update(key[5:] for key in self.stats if key.startswith("proc:"))
                self.installed_apps = {}
                for proc in sorted(processes):
                    name, emoji, category, subtitle = windows_app_info(proc)
                    key = "proc:" + proc
                    self.installed_apps[key] = {
                        "key": key, "app_path": proc, "bundle_name": proc, "name": name,
                        "emoji": emoji, "category": category, "subtitle": subtitle,
                    }
            return
        apps = {}
        apps["sys:apple"] = {
            "key": "sys:apple",
            "app_path": "",
            "bundle_name": "Apple System",
            "name": "苹果 iCloud 同步与系统后台更新",
            "emoji": "🍎",
            "category": "system",
            "subtitle": "包含 iCloud 云盘/相册同步、App Store 下载、macOS 系统更新等隐藏流量大户",
        }

        scan_dirs = [Path("/Applications"), HOME / "Applications"]
        for d in scan_dirs:
            if not d.exists():
                continue
            for entry in sorted(d.iterdir(), key=lambda p: p.name.lower()):
                if not entry.name.endswith(".app") or entry.name == "Clash Verge.app":
                    continue
                app_path = f"/Applications/{entry.name}" if d == Path("/Applications") else str(entry)
                key = f"app:{app_path}"
                bundle_name = entry.name
                if bundle_name in KNOWN_APPS:
                    cn_name, emoji, cat, desc = KNOWN_APPS[bundle_name]
                else:
                    cn_name = bundle_name[:-4]
                    emoji = "📦"
                    cat = "other"
                    desc = f"本地应用程序 ({bundle_name})"
                apps[key] = {
                    "key": key,
                    "app_path": app_path,
                    "bundle_name": bundle_name,
                    "name": cn_name,
                    "emoji": emoji,
                    "category": cat,
                    "subtitle": desc,
                }

        safari_key = "app:/Applications/Safari.app"
        if safari_key not in apps:
            cn_name, emoji, cat, desc = KNOWN_APPS["Safari.app"]
            apps[safari_key] = {
                "key": safari_key,
                "app_path": "/Applications/Safari.app",
                "bundle_name": "Safari.app",
                "name": cn_name,
                "emoji": emoji,
                "category": cat,
                "subtitle": desc,
            }

        with self.lock:
            self.installed_apps = apps

    def classify_connection(self, conn: dict):
        md = conn.get("metadata") or {}
        proc = (md.get("process") or "").strip()
        proc_path = (md.get("processPath") or "").strip()
        host = (md.get("host") or md.get("destinationIP") or "").strip().lower()
        rule_payload = (conn.get("rulePayload") or "").strip().lower()

        if WINDOWS:
            exe = windows_support.executable_name(proc or proc_path)
            if exe:
                if exe.startswith(("mihomo", "verge-mihomo", "clash-verge")):
                    return ("sys:clash_verge", "Clash Verge 内核", "⚡", "system", exe, "", exe, False)
                name, emoji, category, subtitle = windows_app_info(exe)
                return (f"proc:{exe}", name, emoji, category, subtitle, "", exe, True)
            # Fall through to host-based attribution if Mihomo omits the process.

        if "WebKit.Networking" in proc or "Safari.app" in proc_path:
            info = self.installed_apps.get("app:/Applications/Safari.app", {})
            return (
                "app:/Applications/Safari.app",
                info.get("name", "Safari 浏览器"),
                "🧭",
                "browser",
                info.get("subtitle", "苹果自带浏览器"),
                "",
                "Safari",
                True,
            )

        if proc in KNOWN_PROCS and proc_path.startswith("/Library/PrivilegedHelperTools/"):
            kp = KNOWN_PROCS[proc]
            origin = self.origin_tracer.get_origin(proc, proc_path)
            return (f"proc:{proc}", kp["cn_name"], kp["emoji"], "audio", kp["desc"], origin, proc, True)

        if proc_path:
            m = OUTER_APP_RE.match(proc_path)
            if m and not proc_path.startswith(("/System/Library/CoreServices/", "/System/Library/PrivateFrameworks/")):
                outer_app = m.group(1)
                bundle_name = os.path.basename(outer_app)
                if bundle_name == "Clash Verge.app":
                    return ("sys:clash_verge", "Clash Verge 自身测速/订阅检查", "⚡", "system", "代理客户端自身节点延迟检测", "", "clash-verge", False)
                if bundle_name in ("UA Mixer Engine.app", "UAD Meter & Control Panel.app", "UAD Console.app"):
                    return ("app:/Applications/UA Connect.app", "UA Connect / UAD 声卡组件", "🎚️", "audio", "Universal Audio 声卡与插件后台", "来源：Universal Audio 声卡软件", proc, True)
                if bundle_name == "SoundGrid Driver Control Panel.app":
                    return ("app:/Applications/Waves Central.app", "Waves SoundGrid 组件", "🌊", "audio", "Waves 音频驱动后台", "来源：Waves 音频插件", proc, True)

                norm_path = f"/Applications/{bundle_name}" if (Path("/Applications") / bundle_name).exists() else outer_app
                key = f"app:{norm_path}"
                origin_note = ""
                if "/Desktop/" in outer_app:
                    origin_note = "来源：你桌面上的应用程序"
                elif "/AppTranslocation/" in outer_app:
                    origin_note = f"来源：应用程序 {bundle_name}"

                info = self.installed_apps.get(key)
                if info:
                    return (key, info["name"], info["emoji"], info["category"], info["subtitle"], origin_note, proc, True)
                if bundle_name in KNOWN_APPS:
                    cn, em, cat, sub = KNOWN_APPS[bundle_name]
                    return (key, cn, em, cat, sub, origin_note, proc, True)
                return (key, bundle_name[:-4], "📦", "other", f"本地应用程序 ({bundle_name})", origin_note, proc, True)

        if not WINDOWS and (proc in APPLE_SYSTEM_PROCS or proc_path.startswith(("/System/Library/", "/usr/libexec/", "/usr/sbin/"))):
            return (
                "sys:apple",
                "苹果 iCloud 同步与系统后台更新",
                "🍎",
                "system",
                f"macOS 系统后台服务 ({proc or 'iCloud'})",
                "来源：苹果 macOS 系统自带后台",
                proc,
                True,
            )

        if proc:
            if "mihomo" in proc.lower() or "clash" in proc.lower():
                return ("sys:clash_verge", "Clash Verge 自身测速/订阅检查", "⚡", "system", proc, "", proc, False)
            if proc.lower() == "ollama":
                return ("app:/Applications/Ollama.app", "Ollama 本地大模型", "🦙", "ai_foreign", "模型下载与推理服务", "来源：Ollama.app", proc, True)
            if proc in ("steam_osx", "Steam Helper"):
                return ("app:/Applications/Steam.app", "Steam 游戏平台", "🎮", "game", "Steam 客户端与游戏下载", "来源：Steam.app", proc, True)
            if proc == "NTKDaemon":
                return ("app:/Applications/Native Access.app", "Native Access (NI 音源)", "🎹", "audio", "NI 后台下载守护进程", "来源：Native Access.app", proc, True)

            origin = self.origin_tracer.get_origin(proc, proc_path)
            if proc in KNOWN_PROCS:
                kp = KNOWN_PROCS[proc]
                return (f"proc:{proc}", kp["cn_name"], kp["emoji"], "other", kp["desc"], origin, proc, True)

            return (
                f"proc:{proc}",
                f"{proc} (后台/命令行组件)",
                "⚙️",
                "other",
                f"程序路径: {proc_path or proc}",
                origin or "来源：本机后台命令行或插件服务",
                proc,
                True,
            )

        h = host or rule_payload
        if any(x in h for x in ("googleapis.com", "google.com", "gstatic.com", "1e100.net")):
            return ("legacy:google_ai", "Google / Antigravity 云服务 (早期连接)", "✨", "ai_foreign", "开启监控前已建立的 Google / AI 长连接", "来源：Antigravity 或 Chrome 浏览器", "", False)
        if any(x in h for x in ("hf.co", "huggingface.co", "hf-mirror.com")):
            return ("dom:hf.co", "HuggingFace AI 模型下载 (hf.co)", "🤗", "ai_foreign", "AI 模型权重文件下载，体积较大", "来源：后台模型下载脚本", "curl", True)
        if any(x in h for x in ("openai.com", "chatgpt.com", "oaistatic.com")):
            return ("legacy:openai", "ChatGPT / OpenAI (早期连接)", "🧠", "ai_foreign", "OpenAI 对话与实时连接", "来源：ChatGPT 客户端或浏览器", "", False)
        if any(x in h for x in ("apple.com", "icloud.com", "mzstatic.com", "cdn-apple.com")):
            return ("sys:apple", "苹果 iCloud 同步与系统后台更新", "🍎", "system", "Apple / iCloud 服务连接", "来源：苹果 macOS 系统自带后台", "", True)
        if any(x in h for x in ("doubao.com", "feishu.cn", "bytedance", "snssdk", "douyin")):
            return ("legacy:bytedance", "豆包 / 抖音 / 飞书 (早期连接)", "🤖", "domestic", "字节跳动国内服务长连接", "来源：豆包 / 抖音客户端", "", False)
        if any(x in h for x in ("qq.com", "weixin", "wechat", "tencent", "myqcloud")):
            return ("legacy:tencent", "微信 / 腾讯服务 (早期连接)", "💬", "domestic", "腾讯系国内长连接", "来源：微信 / QQ 客户端", "", False)
        if any(x in h for x in ("baidu.com", "bdurl.net", "baidupcs")):
            return ("legacy:baidu", "百度网盘 / 百度服务 (早期连接)", "☁️", "domestic", "百度系国内连接", "来源：百度系客户端", "", False)
        if conn.get("rule") == "GeoIP" and conn.get("rulePayload", "").lower() == "cn":
            return ("legacy:cn_direct", "国内常规网络服务 (早期连接)", "🏠", "domestic", f"国内 IP 直连 ({host})", "来源：国内常规软件", "", False)
        return ("legacy:other", f"其他网络服务 ({host or '未知'})", "🌐", "other", "开启监控前已建立的历史连接", "", "", False)

    def note_proxy_traffic(self, key, entry, host, node, download, upload, now):
        if not self.alert_sampling_ready or not self.settings["presets"].get("large_traffic_alerts"):
            return
        window = self.traffic_alert_windows.get(key)
        if window is None or now - window["last"] >= TRAFFIC_ALERT_IDLE_SECONDS:
            window = {"last": now, "download": 0, "upload": 0, "level": 0}
            self.traffic_alert_windows[key] = window
        window["last"] = now
        window["download"] += download
        window["upload"] += upload
        total = window["download"] + window["upload"]
        level = total // TRAFFIC_ALERT_BYTES
        if level <= window["level"]:
            return
        window["level"] = level
        alert = {
            "key": key, "name": entry["name"], "origin": entry.get("origin") or "",
            "host": host, "node": node, "download": window["download"], "upload": window["upload"],
            "time": now,
        }
        self.traffic_alerts.insert(0, alert)
        del self.traffic_alerts[15:]
        text = (
            f"{alert['name']} · 已用 {total / (1024 * 1024):.0f} MiB 节点流量"
            f"（下载 {alert['download'] / (1024 * 1024):.0f}，上传 {alert['upload'] / (1024 * 1024):.0f}）"
        )
        # Desktop notifications can appear on the lock screen. Keep project and host details in the dashboard.
        script = 'on run argv\n display notification (item 1 of argv) with title "Clash 流量提醒"\nend run'
        try:
            if WINDOWS:
                if self._notification is None or self._notification.poll() is not None:
                    self._notification = windows_support.show_notification(text)
                return
            subprocess.Popen(
                ["/usr/bin/osascript", "-e", script, text],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def poll_once(self):
        if not self._poll_lock.acquire(blocking=False):
            return
        try:
            self._poll_once()
        finally:
            self._poll_lock.release()

    def _poll_once(self):
        now = time.time()
        dt = (now - self._last_poll_ts) if self._last_poll_ts > 0 else 1.0
        dt = max(0.2, min(5.0, dt))
        self._last_poll_ts = now
        tkey = today_key()

        st_v, ver_data = self.mihomo.request("GET", "/version", timeout=2.0)
        if st_v != 200 or not isinstance(ver_data, dict):
            with self.lock:
                self.connected = False
                self.clash_speed_dl = 0.0
                self.clash_speed_ul = 0.0
                self.wifi_speed_dl = 0.0
                self.wifi_speed_ul = 0.0
            return

        st_cfg, cfg_data = self.mihomo.request("GET", "/configs", timeout=2.5)
        st_prx, prx_data = self.mihomo.request("GET", "/proxies", timeout=2.5)
        st_con, con_data = self.mihomo.request("GET", "/connections", timeout=3.5)

        with self.lock:
            self.connected = True
            self.mihomo_version = ver_data.get("version", "")

            if st_cfg == 200 and isinstance(cfg_data, dict):
                self.clash_mode = cfg_data.get("mode", "rule")
                tun_info = cfg_data.get("tun") or {}
                self.tun_enabled = bool(tun_info.get("enable"))

            if st_prx == 200 and isinstance(prx_data, dict):
                raw_proxies = prx_data.get("proxies") or {}
                groups = []
                for gname, ginfo in raw_proxies.items():
                    if ginfo.get("type") == "Selector" and gname != "GLOBAL":
                        groups.append({
                            "name": gname,
                            "now": ginfo.get("now", ""),
                            "all": ginfo.get("all") or [],
                        })
                main_g = self._detect_main_group_from_yaml()
                if main_g:
                    self.main_proxy_group = main_g
                elif groups:
                    self.main_proxy_group = groups[0]["name"]
                self.proxy_groups = groups

            if st_con == 200 and isinstance(con_data, dict):
                conns = con_data.get("connections") or []
                is_initial_empty = (len(self.stats) == 0 and len(self.seen_conns) == 0)
                day_bucket = self.daily_totals.setdefault(tkey, {
                    "clash_dl": 0, "clash_ul": 0, "clash_billed": 0, "wifi_dl": 0, "wifi_ul": 0
                })

                tick_clash_dl = 0
                tick_clash_ul = 0
                tick_wifi_dl = 0
                tick_wifi_ul = 0
                active_counts = {}
                item_tick = {}
                current_ids = set()

                for c in conns:
                    cid = c.get("id")
                    if not cid:
                        continue
                    current_ids.add(cid)
                    dl = int(c.get("download") or 0)
                    ul = int(c.get("upload") or 0)
                    chains = c.get("chains") or []
                    leaf_node = chains[0] if chains else "DIRECT"
                    is_wifi = (leaf_node in ("DIRECT", "REJECT", "PASS", bandwidth_limiter.THROTTLE_PROXY_NAME))

                    prev = self.seen_conns.get(cid)
                    if prev is None:
                        d_dl, d_ul = dl, ul
                    else:
                        d_dl = max(0, dl - prev[0])
                        d_ul = max(0, ul - prev[1])

                    self.seen_conns[cid] = [dl, ul]

                    key, name, emoji, cat, subtitle, origin_label, proc_name, can_route = self.classify_connection(c)
                    active_counts[key] = active_counts.get(key, 0) + 1
                    raw_path = ((c.get("metadata") or {}).get("processPath") or "").strip()

                    entry = self.stats.get(key)
                    if not entry:
                        entry = {
                            "key": key,
                            "name": name,
                            "emoji": emoji,
                            "category": cat,
                            "subtitle": subtitle,
                            "origin": origin_label,
                            "proc_name": proc_name,
                            "raw_path": raw_path,
                            "can_route": can_route,
                            "clash_dl": 0,
                            "clash_ul": 0,
                            "clash_billed": 0,
                            "wifi_dl": 0,
                            "wifi_ul": 0,
                            "daily": {},
                            "hosts": {},
                            "last_active": now,
                        }
                        self.stats[key] = entry
                    else:
                        entry["name"] = name
                        entry["emoji"] = emoji
                        entry["category"] = cat
                        entry["subtitle"] = subtitle
                        entry["can_route"] = can_route
                        entry.setdefault("daily", {})
                        if proc_name:
                            entry["proc_name"] = proc_name
                        if raw_path:
                            entry["raw_path"] = raw_path
                        if origin_label and (not entry.get("origin") or "由「" in origin_label or "桌面项目" in origin_label):
                            entry["origin"] = origin_label

                    if d_dl > 0 or d_ul > 0:
                        entry["last_active"] = now
                        app_day = entry["daily"].setdefault(tkey, {"cdl": 0, "cul": 0, "cb": 0, "wdl": 0, "wul": 0})
                        md = c.get("metadata") or {}
                        host_label = (md.get("host") or md.get("destinationIP") or "未知地址").strip()
                        h_rec = entry["hosts"].get(host_label)
                        if not h_rec:
                            if len(entry["hosts"]) > 40:
                                smallest_h = min(entry["hosts"].items(), key=lambda kv: kv[1].get("c", 0) + kv[1].get("w", 0))[0]
                                entry["hosts"].pop(smallest_h, None)
                            h_rec = {"c": 0, "w": 0, "node": leaf_node}
                            entry["hosts"][host_label] = h_rec
                        h_rec["node"] = leaf_node

                        it_spd = item_tick.setdefault(key, {"clash": 0, "wifi": 0})
                        if is_wifi:
                            entry["wifi_dl"] += d_dl
                            entry["wifi_ul"] += d_ul
                            app_day["wdl"] += d_dl
                            app_day["wul"] += d_ul
                            day_bucket["wifi_dl"] += d_dl
                            day_bucket["wifi_ul"] += d_ul
                            h_rec["w"] += (d_dl + d_ul)
                            if not is_initial_empty or prev is not None:
                                tick_wifi_dl += d_dl
                                tick_wifi_ul += d_ul
                                it_spd["wifi"] += (d_dl + d_ul)
                        else:
                            mult = parse_node_multiplier(leaf_node)
                            billed_inc = int((d_dl + d_ul) * mult)
                            entry["clash_dl"] += d_dl
                            entry["clash_ul"] += d_ul
                            entry["clash_billed"] += billed_inc
                            app_day["cdl"] += d_dl
                            app_day["cul"] += d_ul
                            app_day["cb"] += billed_inc
                            day_bucket["clash_dl"] += d_dl
                            day_bucket["clash_ul"] += d_ul
                            day_bucket["clash_billed"] += billed_inc
                            h_rec["c"] += (d_dl + d_ul)
                            self.note_proxy_traffic(key, entry, host_label, leaf_node, d_dl, d_ul, now)
                            if not is_initial_empty or prev is not None:
                                tick_clash_dl += d_dl
                                tick_clash_ul += d_ul
                                it_spd["clash"] += (d_dl + d_ul)

                self.alert_sampling_ready = True
                self.traffic_alert_windows = {
                    key: window for key, window in self.traffic_alert_windows.items()
                    if now - window["last"] < TRAFFIC_ALERT_IDLE_SECONDS
                }

                stale_ids = [cid for cid in self.seen_conns if cid not in current_ids]
                for cid in stale_ids:
                    del self.seen_conns[cid]

                self.active_counts = active_counts
                self.clash_speed_dl = tick_clash_dl / dt
                self.clash_speed_ul = tick_clash_ul / dt
                self.wifi_speed_dl = tick_wifi_dl / dt
                self.wifi_speed_ul = tick_wifi_ul / dt
                self.item_speeds = {
                    k: {"clash": v["clash"] / dt, "wifi": v["wifi"] / dt}
                    for k, v in item_tick.items()
                }
                media_now, media_labels = bandwidth_limiter.is_media_active_in_connections(conns, self.item_speeds)
                if media_now:
                    self._media_active = True
                    self._media_labels = media_labels
                    self._media_last_seen_ts = now
                elif self._media_active and (now - self._media_last_seen_ts) >= 15.0:
                    self._media_active = False
                    self._media_labels = []

        self._save_counter += 1
        if self._save_counter >= 6:
            self._save_counter = 0
            try:
                self._save_stats()
            except Exception:
                pass

    def _detect_main_group_from_yaml(self) -> str:
        cv_path = CV_DIR / "clash-verge.yaml"
        if not cv_path.exists():
            return ""
        try:
            with open(cv_path, encoding="utf-8", errors="replace") as f:
                in_pg = False
                for line in f:
                    if re.match(r"^[a-zA-Z0-9_-]+:", line):
                        in_pg = line.startswith("proxy-groups:")
                        continue
                    if in_pg:
                        m = re.search(r"-\s*name:\s*(.+)", line)
                        if m:
                            return m.group(1).strip().strip("'\"")
        except Exception:
            pass
        return ""

    def _read_subscription_quota(self):
        pf = CV_DIR / "profiles.yaml"
        if not pf.exists():
            return None
        try:
            txt = pf.read_text(encoding="utf-8", errors="replace")
            m_cur = re.search(r"^current:\s*(\S+)", txt, re.M)
            cur_uid = m_cur.group(1).strip() if m_cur else ""

            # Split items blocks by "- uid:"
            blocks = re.split(r"(?=^-\s+uid:\s*)", txt, flags=re.M)
            target_block = ""
            if cur_uid:
                for b in blocks:
                    if re.search(r"^-\s+uid:\s*" + re.escape(cur_uid) + r"\b", b, re.M):
                        target_block = b
                        break
            if not target_block:
                for b in blocks:
                    if "type: remote" in b:
                        target_block = b
                        break
            if not target_block:
                return None

            m_name = re.search(r"^\s*name:\s*(.+)$", target_block, re.M)
            m_up = re.search(r"^\s*upload:\s*(\d+)", target_block, re.M)
            m_dl = re.search(r"^\s*download:\s*(\d+)", target_block, re.M)
            m_tot = re.search(r"^\s*total:\s*(\d+)", target_block, re.M)
            m_exp = re.search(r"^\s*expire:\s*(\d+)", target_block, re.M)
            if m_tot:
                up = int(m_up.group(1)) if m_up else 0
                dl = int(m_dl.group(1)) if m_dl else 0
                tot = int(m_tot.group(1))
                used = up + dl
                return {
                    "name": m_name.group(1).strip() if m_name else "当前机场套餐",
                    "used_bytes": used,
                    "total_bytes": tot,
                    "remain_bytes": max(0, tot - used),
                    "expire_ts": int(m_exp.group(1)) if m_exp else 0,
                }
        except Exception:
            pass
        return None

    def _build_warnings(self):
        warnings = []
        if self.connected and self.clash_mode == "global":
            warnings.append({
                "id": "mode_global",
                "level": "high",
                "title": "当前处于「全局代理模式」，所有国内流量都在扣套餐！",
                "desc": "刷国内视频、微信收发文件都会走海外节点。建议立即切回「规则模式」。",
                "action_label": "一键切回规则模式",
                "action": {"type": "set_mode_rule"},
            })

        for g in self.proxy_groups:
            gname = g["name"]
            now_node = g["now"]
            mult = parse_node_multiplier(now_node)
            if mult > 1.05:
                alt_node = ""
                for cand in g["all"]:
                    if cand in ("DIRECT", "REJECT") or any(w in cand for w in ("剩余", "到期", "套餐", "官网")):
                        continue
                    if 0.1 <= parse_node_multiplier(cand) <= 1.05:
                        alt_node = cand
                        break
                if alt_node:
                    warnings.append({
                        "id": f"mult_{gname}",
                        "level": "medium",
                        "title": f"分组「{gname}」当前选了 {mult:g}倍扣流节点 ({now_node})",
                        "desc": f"在该分组下每用 1GB 实际会扣掉 {mult:g}GB 套餐流量！可一键换成 1倍节点（{alt_node}）。",
                        "action_label": f"换成 1倍节点 ({alt_node})",
                        "action": {"type": "switch_group_node", "group": gname, "node": alt_node},
                    })

            steam_key = "proc:steam.exe" if WINDOWS else "app:/Applications/Steam.app"
            if "steam" in gname.lower() and now_node != "DIRECT" and self.settings["app_policies"].get(steam_key) != "DIRECT":
                warnings.append({
                    "id": "steam_proxy",
                    "level": "low",
                    "title": f"「{gname}」当前走加速节点 ({now_node})",
                    "desc": "如果用 Steam 下载/更新大型游戏会消耗大量代理流量，下游戏时建议让 Steam 走家里 Wi-Fi。",
                    "action_label": "把 Steam 设为走家里 Wi-Fi",
                    "action": {"type": "set_app_direct", "key": steam_key},
                })
        return warnings

    def _effective_policy_info(self, key: str, hosts_dict: dict = None):
        explicit = self.settings["app_policies"].get(key)
        if explicit in ("DIRECT", "PROXY"):
            return (explicit, "📌 你已手动固定")
        if explicit == "LOCKED_AUTO":
            return ("AUTO", "📌 你已固定为智能默认")

        if self.settings.get("autopilot_enabled"):
            ap_rec = self.settings.get("auto_policies", {}).get(key)
            if ap_rec:
                pol = ap_rec["policy"]
                return (f"AUTO_{pol}", f"🤖 自动托管：{'已切至家里Wi-Fi' if pol == 'DIRECT' else '已保持加速器'}")
            if hosts_dict and (key in SHARED_CLI_KEYS or key.startswith("dom:")):
                auto_doms = self.settings.get("auto_domains", {})
                matched_direct = [h for h in hosts_dict if auto_doms.get(h, {}).get("policy") == "DIRECT"]
                if matched_direct:
                    return ("AUTO_DIRECT", f"🤖 自动托管：{matched_direct[0]} 已切至家里Wi-Fi")

        presets = self.settings["presets"]
        if key == "sys:apple" and presets.get("apple_direct"):
            return ("DIRECT_PRESET", "已随省流开关走 Wi-Fi")
        if WINDOWS and key.startswith("proc:"):
            category = windows_app_info(key[5:])[2]
            if ((category == "domestic" and presets.get("domestic_hogs_direct"))
                    or (category == "audio" and presets.get("audio_managers_direct"))):
                return ("DIRECT_PRESET", "已随省流开关走直连")
        if key.startswith("app:"):
            ap = key[4:]
            if presets.get("domestic_hogs_direct") and ap in DOMESTIC_HOG_APPS:
                return ("DIRECT_PRESET", "已随省流开关走 Wi-Fi")
            if presets.get("audio_managers_direct") and ap in AUDIO_MANAGER_APPS:
                return ("DIRECT_PRESET", "已随省流开关走 Wi-Fi")
        if key == "dom:hf.co" and presets.get("model_mirrors_direct"):
            return ("DIRECT_PRESET", "已随省流开关走 Wi-Fi")
        return ("AUTO", "")

    def build_rule_tuples(self):
        rules = []
        seen = set()

        def add_r(rtype: str, payload: str, target: str):
            if not payload or "," in payload or any(ord(c) < 32 for c in payload):
                return
            sig = (rtype, payload)
            if sig not in seen:
                seen.add(sig)
                rules.append((rtype, payload, target))

        def emit_key_rules(key: str, target_tok: str):
            if key == "sys:apple":
                for p in sorted(APPLE_SYSTEM_PROCS):
                    add_r("PROCESS-NAME", p, target_tok)
                for dom in ["icloud.com", "icloud-content.com", "cdn-apple.com", "mzstatic.com", "apple-cloudkit.com", "aaplimg.com"]:
                    add_r("DOMAIN-SUFFIX", dom, target_tok)
            elif key == "app:/Applications/Safari.app":
                add_r("PROCESS-PATH-REGEX", "/Safari\\.app/", target_tok)
                add_r("PROCESS-NAME", "com.apple.WebKit.Networking", target_tok)
            elif key.startswith("app:"):
                app_path = key[4:]
                add_r("PROCESS-PATH-REGEX", escape_path_for_mihomo_regex(app_path), target_tok)
                if app_path.endswith("/Steam.app"):
                    add_r("PROCESS-NAME", "steam_osx", target_tok)
                elif app_path.endswith("/Native Access.app"):
                    add_r("PROCESS-NAME", "NTKDaemon", target_tok)
                elif app_path.endswith("/Ollama.app"):
                    add_r("PROCESS-NAME", "ollama", target_tok)
            elif key.startswith("proc:"):
                name = key[5:]
                if WINDOWS:
                    if windows_support.executable_name(name) == name:
                        add_r("PROCESS-NAME-REGEX", r"(?i)^" + re.escape(name) + "$", target_tok)
                else:
                    add_r("PROCESS-NAME", name, target_tok)
            elif key.startswith("dom:"):
                add_r("DOMAIN-SUFFIX", key[4:], target_tok)

        manual_map = self.settings.get("app_policies", {})

        throttle_cfg = self.settings.get("throttle") or {}
        if throttle_cfg.get("enabled"):
            for tkey in self._collect_throttled_keys():
                if manual_map.get(tkey) == "PROXY":
                    continue
                emit_key_rules(tkey, bandwidth_limiter.THROTTLE_PROXY_NAME)

        for key, pol in manual_map.items():
            if pol == "DIRECT":
                emit_key_rules(key, "DIRECT")
            elif pol == "PROXY":
                emit_key_rules(key, "__MAIN_PROXY__")

        for item in self.settings.get("custom_domains", []):
            dom = (item.get("domain") or "").strip().lower()
            pol = item.get("policy")
            if dom and pol in ("DIRECT", "PROXY"):
                dom = re.sub(r"^https?://", "", dom).split("/")[0].lstrip("*.")
                if dom:
                    add_r("DOMAIN-SUFFIX", dom, "DIRECT" if pol == "DIRECT" else "__MAIN_PROXY__")

        if self.settings.get("autopilot_enabled"):
            blacklist = set(self.settings.get("auto_blacklist", []))
            for dom, dinfo in self.settings.get("auto_domains", {}).items():
                if f"dom:{dom}" in blacklist:
                    continue
                if dinfo.get("policy") == "DIRECT":
                    add_r("DOMAIN-SUFFIX", dom, "DIRECT")

            for key, ainfo in self.settings.get("auto_policies", {}).items():
                if key in manual_map or f"key:{key}" in blacklist:
                    continue
                if ainfo.get("policy") == "DIRECT":
                    emit_key_rules(key, "DIRECT")
                elif ainfo.get("policy") == "PROXY":
                    emit_key_rules(key, "__MAIN_PROXY__")

        presets = self.settings.get("presets", {})
        if not WINDOWS and presets.get("apple_direct") and manual_map.get("sys:apple") not in ("PROXY", "LOCKED_AUTO"):
            emit_key_rules("sys:apple", "DIRECT")

        if WINDOWS:
            for proc, (_, _, category, _) in WINDOWS_APPS.items():
                key = "proc:" + proc
                if key in manual_map:
                    continue
                if ((category == "domestic" and presets.get("domestic_hogs_direct"))
                        or (category == "audio" and presets.get("audio_managers_direct"))):
                    emit_key_rules(key, "DIRECT")

        if not WINDOWS and presets.get("domestic_hogs_direct"):
            for ap in DOMESTIC_HOG_APPS:
                if manual_map.get(f"app:{ap}") in ("PROXY", "LOCKED_AUTO"):
                    continue
                emit_key_rules(f"app:{ap}", "DIRECT")

        if not WINDOWS and presets.get("audio_managers_direct"):
            for ap in AUDIO_MANAGER_APPS:
                if manual_map.get(f"app:{ap}") in ("PROXY", "LOCKED_AUTO"):
                    continue
                emit_key_rules(f"app:{ap}", "DIRECT")

        if presets.get("model_mirrors_direct"):
            for dom in DOMESTIC_DOWNLOAD_DOMAINS:
                add_r("DOMAIN-SUFFIX", dom, "DIRECT")

        return rules

    def apply_to_clash_verge(self, restore=False):
        with self.lock:
            def fail(message):
                self.rules_error = message
                self._save_settings()
                return False

            source = CV_DIR / "clash-verge.yaml"
            try:
                source_revision = source.stat().st_mtime_ns
                raw = source.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                return fail("无法读取 Clash Verge 生成的配置。请先打开 Clash Verge 并载入订阅。")
            if "# >>> SMART_CONTROLLER_START" in raw:
                return fail("检测到旧版管家的配置标记。请停用旧版并在 Clash Verge 中重新载入原订阅后再试。")
            status, config = self.mihomo.request("GET", "/configs", timeout=3)
            if status != 200 or not isinstance(config, dict):
                return fail("无法读取 Clash 的运行状态。")
            mode = config.get("mode")
            tun = (config.get("tun") or {}).get("enable")
            if mode not in ("rule", "global", "direct") or not isinstance(tun, bool):
                return fail("当前内核未提供可安全保留的模式或虚拟网卡状态。")

            rule_tuples = [] if restore else self.build_rule_tuples()
            fallback = not restore and bool(self.settings["presets"].get("fallback_direct"))
            main_group = self.main_proxy_group
            if any(target == "__MAIN_PROXY__" for _, _, target in rule_tuples):
                status, groups = self.mihomo.request("GET", "/proxies", timeout=3)
                if (status != 200 or not isinstance(groups, dict)
                        or not (groups.get("proxies", {}).get(main_group) or {}).get("all")
                        or "," in main_group or any(c in main_group for c in "\r\n")):
                    return fail("未找到可用的主代理组，原有分流仍生效。")
            extra_proxies = None
            if not restore and (self.settings.get("throttle") or {}).get("enabled"):
                try:
                    tport = self.throttle_proxy.start()
                    extra_proxies = [{
                        "name": bandwidth_limiter.THROTTLE_PROXY_NAME,
                        "type": "socks5",
                        "server": "127.0.0.1",
                        "port": tport,
                        "udp": False,
                    }]
                except OSError as exc:
                    return fail(f"无法启动本地限速代理：{exc}")
            rules = [
                f"{kind},{value},{main_group if target == '__MAIN_PROXY__' else target}"
                for kind, value, target in rule_tuples
            ]
            try:
                payload = self._transform_clash_verge_yaml(raw, rules, fallback, mode, tun, extra_proxies=extra_proxies)
                if source.stat().st_mtime_ns != source_revision:
                    return fail("Clash 正在更新配置，请稍后重试。")
            except (OSError, ValueError) as exc:
                return fail(str(exc))
            status, _ = self.mihomo.request("PUT", "/configs?force=true", {"payload": payload}, timeout=8)
            if status != 204:
                return fail("Clash 未接受规则。请确认内核和订阅配置正常后再试。")

            self.rules_error = ""
            self._source_revision = source_revision
            self.settings["last_injected_rules"] = rules
            self.settings["routing_enabled"] = bool(rules or fallback)
            self._save_settings()
            throttle_enabled = not restore and bool((self.settings.get("throttle") or {}).get("enabled"))
            self._applied_throttle_port = self.throttle_proxy.port if throttle_enabled else 0
        # Close pre-existing DIRECT connections of throttled downloaders & leaking proxy connections of DIRECT domains.
        if not restore:
            threading.Thread(
                target=lambda: (
                    self._close_bypassed_throttled_connections() if throttle_enabled else 0,
                    self._close_leaking_direct_domain_connections(),
                ),
                daemon=True,
            ).start()
        return True

    def _close_leaking_direct_domain_connections(self) -> int:
        """Close active proxy connections whose domain is configured as DIRECT (prevents post-wake proxy leaks)."""
        with self.lock:
            direct_doms = []
            for item in self.settings.get("custom_domains", []):
                if item.get("policy") == "DIRECT" and item.get("domain"):
                    direct_doms.append(item["domain"].strip().lower())
            if self.settings.get("autopilot_enabled"):
                bl = set(self.settings.get("auto_blacklist", []))
                for dom, dinfo in self.settings.get("auto_domains", {}).items():
                    if f"dom:{dom}" not in bl and dinfo.get("policy") == "DIRECT":
                        direct_doms.append(dom.strip().lower())
        if not direct_doms:
            return 0
        status, data = self.mihomo.request("GET", "/connections", timeout=2.5)
        if status != 200 or not isinstance(data, dict):
            return 0
        closed = 0
        safe_leaves = ("DIRECT", "REJECT", "PASS", bandwidth_limiter.THROTTLE_PROXY_NAME)
        for c in data.get("connections") or []:
            cid = c.get("id")
            if not cid:
                continue
            chains = c.get("chains") or []
            leaf = chains[0] if chains else "DIRECT"
            if leaf in safe_leaves:
                continue
            host = ((c.get("metadata") or {}).get("host") or "").strip().lower()
            if not host:
                continue
            if any(host == d or host.endswith("." + d) for d in direct_doms):
                st, _ = self.mihomo.request("DELETE", f"/connections/{cid}", timeout=1.5)
                if st in (200, 204):
                    closed += 1
        return closed

    def _close_bypassed_throttled_connections(self) -> int:
        """Close pre-existing DIRECT TCP connections of throttled apps so they reconnect through CTM-限速直连."""
        with self.lock:
            tcfg = dict(self.settings.get("throttle") or {})
            manual_map = dict(self.settings.get("app_policies") or {})
        if not tcfg.get("enabled"):
            return 0
        status, data = self.mihomo.request("GET", "/connections", timeout=2.5)
        if status != 200 or not isinstance(data, dict):
            return 0
        closed = 0
        for c in data.get("connections") or []:
            cid = c.get("id")
            if not cid:
                continue
            meta = c.get("metadata") or {}
            if (meta.get("network") or "").lower() != "tcp":
                continue
            chains = c.get("chains") or []
            leaf = chains[0] if chains else "DIRECT"
            if leaf != "DIRECT":
                continue
            key, name, *_ = self.classify_connection(c)
            if manual_map.get(key) == "PROXY":
                continue
            proc_low = (meta.get("process") or "").strip().lower()
            is_throttled = self._is_key_throttled(key, name)
            if not is_throttled and tcfg.get("auto_include_downloaders", True) and proc_low in bandwidth_limiter.DEFAULT_DOWNLOAD_PROCS:
                if (tcfg.get("apps") or {}).get(f"proc:{meta.get('process')}") is not False:
                    is_throttled = True
            if is_throttled:
                st, _ = self.mihomo.request("DELETE", f"/connections/{cid}", timeout=1.5)
                if st in (200, 204):
                    closed += 1
        return closed

    def _get_physical_iface_for_throttle(self):
        if WINDOWS:
            sig = self.prober.network_signature()
            return sig[0] if sig else 0
        return self.prober._get_physical_iface()

    def _is_key_throttled(self, key: str, name: str = "") -> bool:
        tcfg = self.settings.get("throttle") or {}
        apps = tcfg.get("apps") or {}
        if key in apps:
            return bool(apps[key])
        if tcfg.get("auto_include_downloaders", True):
            return bandwidth_limiter.is_default_download_item(key, name)
        return False

    def _collect_throttled_keys(self) -> list:
        tcfg = self.settings.get("throttle") or {}
        apps = tcfg.get("apps") or {}
        keys = []
        seen = set()

        def add_k(k: str):
            if k and k not in seen:
                seen.add(k)
                keys.append(k)

        for k, enabled in apps.items():
            if enabled:
                add_k(k)
        if tcfg.get("auto_include_downloaders", True):
            default_keys = (
                ["proc:baidunetdisk.exe", "proc:baidunetdiskhost.exe", "proc:thunder.exe",
                 "proc:downloadsdkserver.exe", "proc:steam.exe", "proc:qbittorrent.exe",
                 "proc:motrix.exe", "proc:aria2c.exe", "proc:idman.exe"]
                if WINDOWS else
                ["proc:baidunetdiskhost", "app:/Applications/BaiduNetdisk.app",
                 "proc:Thunder", "proc:steam_osx", "proc:qBittorrent",
                 "proc:Transmission", "proc:Motrix", "proc:aria2c"]
            )
            for dk in default_keys:
                if apps.get(dk) is False:
                    continue
                add_k(dk)
            for k, info in list(self.installed_apps.items()):
                if apps.get(k) is False:
                    continue
                if bandwidth_limiter.is_default_download_item(k, info.get("name", "")):
                    add_k(k)
            for k, st in list(self.stats.items()):
                if apps.get(k) is False:
                    continue
                if bandwidth_limiter.is_default_download_item(k, st.get("name", "")):
                    add_k(k)
        return keys

    def run_throttle_cycle(self, force_wifi: bool = False):
        now = time.monotonic()
        with self.lock:
            tcfg = dict(self.settings.get("throttle") or {})
            enabled = bool(tcfg.get("enabled"))
            sleep_full_speed = bool(tcfg.get("sleep_full_speed", False))
            mode = tcfg.get("mode") or "auto"
            isp_max = float(tcfg.get("isp_max_mbs") or 0.0)
            manual_lim = float(tcfg.get("manual_limit_mbs") or 10.0)
            media_active = self._media_active
            prev_pct = self._throttle_pct

        if force_wifi or not self._wifi_link_info or (now - self._wifi_link_checked_at) >= 25.0:
            w_info = bandwidth_limiter.probe_wifi_link_info()
            if WINDOWS and not w_info.get("gateway"):
                sig = self.prober.network_signature()
                if len(sig) >= 3 and sig[2]:
                    w_info["gateway"] = sig[2]
            with self.lock:
                self._wifi_link_info = w_info
                self._wifi_link_checked_at = now
        else:
            with self.lock:
                w_info = dict(self._wifi_link_info)

        if not enabled:
            self.throttle_proxy.set_rate(0.0, 0.0)
            with self.lock:
                self._throttle_pct = 100
                self._throttle_limit_mbs = 0.0
                self._throttle_reason = "未开启限速"
            return

        if sleep_full_speed:
            self.throttle_proxy.set_rate(0.0, 0.0)
            with self.lock:
                self._throttle_pct = 100
                self._throttle_limit_mbs = 0.0
                self._throttle_reason = "🌙 睡觉全速下载已开启，家里 Wi-Fi 100% 放开给网盘下载"
            return

        gw = w_info.get("gateway") or ""
        rtt_ms, lost = bandwidth_limiter.probe_gateway_rtt(gw) if gw else (None, False)
        wifi_eff = float(w_info.get("wifi_effective_mbs") or 0.0)
        if wifi_eff > 0 and isp_max > 0:
            base_max = min(wifi_eff, isp_max)
        elif isp_max > 0:
            base_max = isp_max
        elif wifi_eff > 0:
            base_max = wifi_eff
        else:
            base_max = 12.0

        decision = bandwidth_limiter.compute_adaptive_target(
            mode=mode,
            base_max_mbs=base_max,
            manual_limit_mbs=manual_lim,
            media_active=media_active,
            gateway_rtt_ms=rtt_ms,
            gateway_lost=lost,
            prev_pct=prev_pct,
            band=w_info.get("band") or "",
        )
        lim_mbs = float(decision["limit_mbs"])
        dl_bps = lim_mbs * 1024 * 1024 if lim_mbs > 0 else 0.0
        ul_bps = max(512 * 1024.0, dl_bps * 0.25) if dl_bps > 0 else 0.0
        self.throttle_proxy.set_rate(dl_bps, ul_bps)
        last_sweep = getattr(self, "_last_bypass_sweep_ts", 0.0)
        if (now - last_sweep) >= 12.0:
            self._last_bypass_sweep_ts = now
            self._close_bypassed_throttled_connections()
            self._close_leaking_direct_domain_connections()
        with self.lock:
            self._gateway_rtt_ms = rtt_ms
            self._gateway_lost = lost
            self._throttle_pct = int(decision["pct"])
            self._throttle_limit_mbs = lim_mbs
            self._throttle_reason = decision["reason"]

    def _get_throttle_state(self) -> dict:
        tcfg = self.settings.get("throttle") or {}
        w_info = dict(self._wifi_link_info or {})
        dl_bps, ul_bps, active_conns = self.throttle_proxy.sample_speeds()
        wifi_eff = float(w_info.get("wifi_effective_mbs") or 0.0)
        isp_max = float(tcfg.get("isp_max_mbs") or 0.0)
        if wifi_eff > 0 and isp_max > 0:
            base_max = min(wifi_eff, isp_max)
        elif isp_max > 0:
            base_max = isp_max
        elif wifi_eff > 0:
            base_max = wifi_eff
        else:
            base_max = 12.0
        return {
            "enabled": bool(tcfg.get("enabled")),
            "sleep_full_speed": bool(tcfg.get("sleep_full_speed", False)),
            "mode": tcfg.get("mode") or "auto",
            "isp_max_mbs": isp_max,
            "manual_limit_mbs": float(tcfg.get("manual_limit_mbs") or 10.0),
            "auto_include_downloaders": bool(tcfg.get("auto_include_downloaders", True)),
            "proxy_port": self.throttle_proxy.port,
            "active_conns": active_conns,
            "current_dl_bps": dl_bps,
            "current_ul_bps": ul_bps,
            "wifi_band": w_info.get("band") or "",
            "wifi_phy": w_info.get("phy_mode") or "",
            "wifi_tx_mbps": float(w_info.get("tx_rate_mbps") or 0.0),
            "wifi_effective_mbs": wifi_eff,
            "base_max_mbs": round(base_max, 2),
            "gateway_rtt_ms": self._gateway_rtt_ms,
            "gateway_lost": self._gateway_lost,
            "media_active": self._media_active,
            "media_labels": list(self._media_labels),
            "effective_pct": self._throttle_pct,
            "effective_limit_mbs": self._throttle_limit_mbs,
            "reason": self._throttle_reason,
            "throttled_count": len(self._collect_throttled_keys()) if tcfg.get("enabled") else 0,
        }

    @staticmethod
    def _transform_clash_verge_yaml(raw, rules, fallback, mode, tun, extra_proxies=None):
        def root_scalar(text, key, value):
            regex = rf"(?m)^{key}:[^\r\n]*"
            return re.sub(regex, f"{key}: {value}", text, count=1) if re.search(regex, text) else f"{key}: {value}\n{text}"

        text = root_scalar(raw, "mode", mode)
        if not re.search(r"(?m)^tun:", text):
            if tun:
                raise ValueError("配置缺少可识别的 TUN 段。")
        else:
            tun_block = re.search(r"(?ms)^tun:[ \t]*\n(?P<body>(?:^[ \t][^\n]*\n|^\n)*)", text)
            if not tun_block or not re.search(r"(?m)^([ \t]+)enable:[ \t]*(true|false)(?:[ \t]*#.*)?[ \t]*$", tun_block["body"]):
                raise ValueError("此 Clash 配置的 TUN 格式暂不支持。")
            tun_body = re.sub(r"(?m)^([ \t]+)enable:.*$", lambda m: m[1] + "enable: " + str(tun).lower(),
                              tun_block["body"], count=1)
            text = text[:tun_block.start("body")] + tun_body + text[tun_block.end("body"):]

        if not rules and not fallback and not extra_proxies:
            return text
        if extra_proxies:
            p_head = re.search(r"(?m)^proxies:[ \t]*(?:\[\])?[ \t]*(?:#.*)?$", text)
            if p_head:
                p_tail = text[p_head.end():]
                p_end_m = re.search(r"(?m)^[^ \t\r\n#-][^\n]*:", p_tail)
                p_end = p_end_m.start() if p_end_m else len(p_tail)
                p_block = p_tail[:p_end]
                p_indent_m = re.search(r"(?m)^([ \t]*)-[ \t]+", p_block)
                p_prefix = p_indent_m[1] if p_indent_m else ""
                p_items = "".join(
                    f"\n{p_prefix}- {json.dumps(px, ensure_ascii=False)}" for px in extra_proxies
                )
                text = text[:p_head.start()] + "proxies:" + p_items + p_block + p_tail[p_end:]
            else:
                p_items = "".join(f"\n- {json.dumps(px, ensure_ascii=False)}" for px in extra_proxies)
                text = f"proxies:{p_items}\n" + text
        if not rules and not fallback:
            return text
        heading = re.search(r"(?m)^rules:[ \t]*(?:\[\])?[ \t]*(?:#.*)?$", text)
        if not heading:
            raise ValueError("此 Clash 配置的 rules 格式暂不支持。")
        rule_start = heading.end()
        tail = text[rule_start:]
        boundary = re.search(r"(?m)^[^ \t\r\n#-][^\n]*:", tail)
        end = boundary.start() if boundary else len(tail)
        block = tail[:end]
        if fallback:
            match_rule = r"""(?m)^([ \t]*-[ \t]*)(?:MATCH,[^\r\n]*|"MATCH,[^"\r\n]*"|'MATCH,[^'\r\n]*')[ \t]*$"""
            block, matches = re.subn(match_rule, lambda m: m[1] + '"MATCH,DIRECT"', block)
            if not matches:
                raise ValueError("找不到可识别的 MATCH 兜底规则。")
        if rules:
            indent = re.search(r"(?m)^([ \t]*)-[ \t]+", block)
            prefix = indent[1] if indent else ""
            items = "".join(f"\n{prefix}- {json.dumps(rule, ensure_ascii=False)}" for rule in rules)
            block = items + block
        text = text[:heading.start()] + "rules:" + block + tail[end:]
        return root_scalar(text, "find-process-mode", "always")

    def reset_traffic_stats(self):
        with self.lock:
            self.stats = {}
            self.daily_totals = {}
            self.traffic_alert_windows.clear()
            self.traffic_alerts.clear()
            self.since_ts = time.time()
        self._save_stats()

    def restore_original_clash_verge(self):
        with self.lock:
            if self.settings["routing_enabled"] and not self.apply_to_clash_verge(restore=True):
                return False
            self.settings["autopilot_enabled"] = False
            self.settings["presets"] = {
                k: v if k in ("large_traffic_alerts", "automatic_node_failover") else False
                for k, v in self.settings["presets"].items()
            }
            self.settings["app_policies"] = {}
            self.settings["auto_policies"] = {}
            self.settings["auto_domains"] = {}
            self.settings["auto_blacklist"] = []
            self.settings["autopilot_logs"] = []
            self.settings["custom_domains"] = []
            self.settings["throttle"]["enabled"] = False
            self.settings["throttle"]["apps"] = {}
            self.throttle_proxy.set_rate(0.0, 0.0)
            self.rules_error = ""
            self._save_settings()
            return True

    def execute_quick_fix(self, action: dict):
        atype = action.get("type")
        if atype == "set_mode_rule":
            self.mihomo.request("PATCH", "/configs", {"mode": "rule"})
            return True
        elif atype == "switch_group_node":
            grp = action.get("group", "")
            node = action.get("node", "")
            if not grp or not node:
                return False
            enc = urllib.parse.quote(grp, safe="")
            with self.lock:
                status, info = self.mihomo.request("GET", f"/proxies/{enc}", timeout=3)
                if status != 200 or not isinstance(info, dict) or node not in (info.get("all") or []):
                    return False
                st, _ = self.mihomo.request("PUT", f"/proxies/{enc}", {"name": node})
                return st == 204
        elif atype == "set_app_direct":
            key = action.get("key", "")
            if key:
                with self.lock:
                    self.settings["app_policies"][key] = "DIRECT"
                return self.apply_to_clash_verge()
        return False

    def get_state_snapshot(self) -> dict:
        tkey = today_key()
        with self.lock:
            clash_dl = sum(v["clash_dl"] for v in self.stats.values())
            clash_ul = sum(v["clash_ul"] for v in self.stats.values())
            clash_billed = sum(v["clash_billed"] for v in self.stats.values())
            wifi_dl = sum(v["wifi_dl"] for v in self.stats.values())
            wifi_ul = sum(v["wifi_ul"] for v in self.stats.values())

            today_rec = self.daily_totals.get(tkey) or {
                "clash_dl": 0, "clash_ul": 0, "clash_billed": 0, "wifi_dl": 0, "wifi_ul": 0
            }
            today_clash = today_rec["clash_dl"] + today_rec["clash_ul"]
            today_wifi = today_rec["wifi_dl"] + today_rec["wifi_ul"]

            # Recent 7 days list
            recent_days = []
            for d in sorted(self.daily_totals.keys(), reverse=True)[:7]:
                dr = self.daily_totals[d]
                dc = dr.get("clash_dl", 0) + dr.get("clash_ul", 0)
                dw = dr.get("wifi_dl", 0) + dr.get("wifi_ul", 0)
                recent_days.append({
                    "date": d,
                    "is_today": d == tkey,
                    "clash_total": dc,
                    "clash_billed": dr.get("clash_billed", dc),
                    "wifi_total": dw,
                    "grand_total": dc + dw,
                })

            traffic_items = []
            for key, v in self.stats.items():
                c_tot = v["clash_dl"] + v["clash_ul"]
                w_tot = v["wifi_dl"] + v["wifi_ul"]
                if c_tot == 0 and w_tot == 0:
                    continue
                app_day = (v.get("daily") or {}).get(tkey) or {"cdl": 0, "cul": 0, "cb": 0, "wdl": 0, "wul": 0}
                day_c_tot = app_day.get("cdl", 0) + app_day.get("cul", 0)
                day_w_tot = app_day.get("wdl", 0) + app_day.get("wul", 0)

                spd = self.item_speeds.get(key, {"clash": 0.0, "wifi": 0.0})
                hosts_dict = v.get("hosts", {})
                top_hosts = sorted(
                    [
                        {
                            "host": h,
                            "desc": describe_host_cn(h, hv.get("node", "")),
                            "clash_bytes": hv["c"],
                            "wifi_bytes": hv["w"],
                            "node": hv.get("node", ""),
                        }
                        for h, hv in hosts_dict.items()
                    ],
                    key=lambda x: x["clash_bytes"] + x["wifi_bytes"],
                    reverse=True,
                )[:8]

                pname = v.get("proc_name") or (key[5:] if key.startswith("proc:") else "")
                origin_str = v.get("origin") or (
                    self.origin_tracer.get_origin(pname, v.get("raw_path", "")) if pname else ""
                )
                adv_type, adv_text = compute_smart_advice(key, v.get("category", "other"), pname, hosts_dict)
                eff_pol, status_note = self._effective_policy_info(key, hosts_dict)
                raw_exp = self.settings["app_policies"].get(key, "")

                if raw_exp in ("DIRECT", "PROXY"):
                    ui_pol = raw_exp
                elif raw_exp == "LOCKED_AUTO":
                    ui_pol = "AUTO"
                elif eff_pol == "AUTO_DIRECT":
                    ui_pol = "DIRECT"
                elif eff_pol == "AUTO_PROXY":
                    ui_pol = "PROXY"
                else:
                    ui_pol = "AUTO"

                traffic_items.append({
                    "key": key,
                    "name": v["name"],
                    "emoji": v["emoji"],
                    "category": v["category"],
                    "subtitle": v["subtitle"],
                    "origin": origin_str,
                    "advice_type": adv_type,
                    "advice_text": adv_text,
                    "can_route": v["can_route"],
                    "policy": eff_pol,
                    "status_note": status_note,
                    "is_manual": bool(raw_exp),
                    "ui_policy": ui_pol,
                    "clash_dl": v["clash_dl"],
                    "clash_ul": v["clash_ul"],
                    "clash_total": c_tot,
                    "clash_billed": v["clash_billed"],
                    "wifi_dl": v["wifi_dl"],
                    "wifi_ul": v["wifi_ul"],
                    "wifi_total": w_tot,
                    "today_clash_total": day_c_tot,
                    "today_wifi_total": day_w_tot,
                    "clash_speed": spd["clash"],
                    "wifi_speed": spd["wifi"],
                    "active_conns": self.active_counts.get(key, 0),
                    "throttled": self._is_key_throttled(key, v["name"]),
                    "top_hosts": top_hosts,
                })

            traffic_items.sort(key=lambda x: (x["clash_total"] * 1.001 + x["wifi_total"]), reverse=True)

            apps_list = []
            cat_order = {"system": 0, "domestic": 1, "audio": 2, "game": 3, "ai_foreign": 4, "browser": 5, "other": 6}
            for key, info in self.installed_apps.items():
                st_rec = self.stats.get(key)
                c_tot = (st_rec["clash_dl"] + st_rec["clash_ul"]) if st_rec else 0
                w_tot = (st_rec["wifi_dl"] + st_rec["wifi_ul"]) if st_rec else 0
                hosts_d = st_rec.get("hosts", {}) if st_rec else {}
                adv_type, adv_text = compute_smart_advice(key, info["category"], "", hosts_d)
                eff_pol, status_note = self._effective_policy_info(key, hosts_d)
                raw_exp = self.settings["app_policies"].get(key, "")
                if raw_exp in ("DIRECT", "PROXY"):
                    ui_pol = raw_exp
                elif raw_exp == "LOCKED_AUTO":
                    ui_pol = "AUTO"
                elif eff_pol == "AUTO_DIRECT":
                    ui_pol = "DIRECT"
                elif eff_pol == "AUTO_PROXY":
                    ui_pol = "PROXY"
                else:
                    ui_pol = "AUTO"

                apps_list.append({
                    **info,
                    "advice_type": adv_type,
                    "advice_text": adv_text,
                    "policy": eff_pol,
                    "status_note": status_note,
                    "is_manual": bool(raw_exp),
                    "ui_policy": ui_pol,
                    "explicit_policy": raw_exp or "AUTO",
                    "clash_total": c_tot,
                    "wifi_total": w_tot,
                    "active_conns": self.active_counts.get(key, 0),
                    "throttled": self._is_key_throttled(key, info["name"]),
                })
            apps_list.sort(key=lambda a: (
                0 if a["is_manual"] else 1,
                cat_order.get(a["category"], 9),
                -(a["clash_total"] + a["wifi_total"]),
                a["name"],
            ))

            return {
                "connected": self.connected,
                "platform": "windows" if WINDOWS else "macos",
                "mihomo_version": self.mihomo_version,
                "tun_enabled": self.tun_enabled,
                "domestic_download_domain_count": len(DOMESTIC_DOWNLOAD_DOMAINS),
                "mode": self.clash_mode,
                "main_proxy_group": self.main_proxy_group,
                "subscription": self._read_subscription_quota(),
                "warnings": self._build_warnings(),
                "autopilot_enabled": bool(self.settings.get("autopilot_enabled")),
                "autopilot_logs": list(self.settings.get("autopilot_logs", []))[:15],
                "presets": dict(self.settings["presets"]),
                "throttle": self._get_throttle_state(),
                "traffic_alerts": list(self.traffic_alerts),
                "custom_domains": list(self.settings["custom_domains"]),
                "active_rule_count": len(self.settings.get("last_injected_rules") or []),
                "rules_error": self.rules_error,
                "node_health": dict(self.node_health),
                "today_date": tkey,
                "recent_days": recent_days,
                "totals": {
                    "since_ts": self.since_ts,
                    "clash_dl": clash_dl,
                    "clash_ul": clash_ul,
                    "clash_total": clash_dl + clash_ul,
                    "clash_billed": clash_billed,
                    "clash_speed_dl": self.clash_speed_dl,
                    "clash_speed_ul": self.clash_speed_ul,
                    "wifi_dl": wifi_dl,
                    "wifi_ul": wifi_ul,
                    "wifi_total": wifi_dl + wifi_ul,
                    "wifi_speed_dl": self.wifi_speed_dl,
                    "wifi_speed_ul": self.wifi_speed_ul,
                    "grand_total": (clash_dl + clash_ul) + (wifi_dl + wifi_ul),
                    "today_clash_dl": today_rec["clash_dl"],
                    "today_clash_ul": today_rec["clash_ul"],
                    "today_clash_total": today_clash,
                    "today_clash_billed": today_rec.get("clash_billed", today_clash),
                    "today_wifi_dl": today_rec["wifi_dl"],
                    "today_wifi_ul": today_rec["wifi_ul"],
                    "today_wifi_total": today_wifi,
                    "today_grand_total": today_clash + today_wifi,
                },
                "traffic_items": traffic_items,
                "apps": apps_list,
                "proxy_groups": self.proxy_groups,
            }


ENGINE = None


def background_poller():
    while True:
        try:
            ENGINE.poll_once()
        except Exception:
            pass
        time.sleep(1.0)


def autopilot_worker():
    while True:
        try:
            ENGINE.run_autopilot_cycle()
            ENGINE._verify_and_heal_active_rules()
        except Exception as exc:
            print(f"自动分流检查失败：{type(exc).__name__}", file=sys.stderr, flush=True)
        time.sleep(3.0)


def node_health_worker():
    while True:
        try:
            ENGINE.run_node_health_check()
        except Exception as exc:
            print(f"节点检测失败：{type(exc).__name__}", flush=True)
        time.sleep(NODE_CHECK_INTERVAL)


def throttle_worker():
    while True:
        try:
            ENGINE.run_throttle_cycle()
        except Exception:
            pass
        time.sleep(4.0)


class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS

    def server_bind(self):
        if WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class RequestHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, data: dict, status: int = 200):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _local_host(self):
        port = self.server.server_address[1]
        candidates = {f"{HOST}:{port}", f"localhost:{port}"}
        return self.headers.get("Host") in candidates

    def _read_json(self) -> dict:
        raw_length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,5}", raw_length) or not 0 < int(raw_length) <= 16384:
            raise ValueError("请求长度无效")
        self.connection.settimeout(4)
        body = json.loads(self.rfile.read(int(raw_length)))
        if not isinstance(body, dict):
            raise ValueError("JSON 请求必须为对象")
        return body

    def do_GET(self):
        if not self._local_host():
            self._send_json({"ok": False, "error": "仅允许本机访问"}, 403)
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            raw = INDEX_HTML.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif parsed.path == "/api/state":
            self._send_json(ENGINE.get_state_snapshot())
        elif parsed.path == "/api/ping":
            self._send_json({"ok": True, "app": APP_ID, "version": VERSION})
        else:
            self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        if (not self._local_host() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}"
                or self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding")):
            self._send_json({"ok": False, "error": "请在本机面板提交 JSON 请求"}, 403)
            return
        parsed = urllib.parse.urlparse(self.path)
        try:
            body = self._read_json()
            numeric_fields = ("isp_max_mbs", "manual_limit_mbs") if parsed.path == "/api/set_throttle_config" else ()
            for key, value in body.items():
                if isinstance(value, (str, bool, dict)):
                    continue
                if key in numeric_fields and type(value) in (int, float) and math.isfinite(value):
                    continue
                raise ValueError("参数类型无效")
            for name in ("key", "preset_id", "domain", "policy", "note", "group", "node", "target_id"):
                if name in body and not isinstance(body[name], str):
                    raise ValueError("参数类型无效")
            if "enabled" in body and type(body["enabled"]) is not bool:
                raise ValueError("参数类型无效")
            if "action" in body and (
                not isinstance(body["action"], dict) or any(not isinstance(v, str) for v in body["action"].values())
            ):
                raise ValueError("参数类型无效")
        except (ValueError, OSError, OverflowError):
            self._send_json({"ok": False, "error": "无效的 JSON 请求"}, 400)
            return

        if parsed.path == "/api/set_autopilot":
            enabled = bool(body.get("enabled"))
            with ENGINE.lock:
                ENGINE.settings["autopilot_enabled"] = enabled
                ENGINE._save_settings()
            if enabled:
                threading.Thread(target=ENGINE.run_autopilot_cycle, daemon=True).start()
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/reprobe_network":
            with ENGINE.lock:
                if not ENGINE.settings.get("autopilot_enabled"):
                    self._send_json({"ok": False, "error": "请先开启自动分流"}, 409)
                    return
                ENGINE._probed_network = None
                ENGINE.prober._network_checked_at = None
            self._send_json({"ok": True})

        elif parsed.path == "/api/undo_autopilot":
            tid = (body.get("target_id") or "").strip()
            if tid:
                ENGINE.undo_autopilot_item(tid)
            self._send_json({"ok": True, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/unlock_manual":
            key = (body.get("key") or "").strip()
            with ENGINE.lock:
                ENGINE.settings["app_policies"].pop(key, None)
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/set_app_policy":
            key = (body.get("key") or "").strip()
            pol = (body.get("policy") or "AUTO").strip().upper()
            if not key or pol not in ("AUTO", "DIRECT", "PROXY"):
                self._send_json({"ok": False, "error": "参数无效"}, 400)
                return
            with ENGINE.lock:
                if pol == "AUTO":
                    if ENGINE.settings.get("autopilot_enabled") and key in ENGINE.settings.get("auto_policies", {}):
                        ENGINE.settings["app_policies"][key] = "LOCKED_AUTO"
                    else:
                        ENGINE.settings["app_policies"].pop(key, None)
                else:
                    ENGINE.settings["app_policies"][key] = pol
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/set_preset":
            pid = (body.get("preset_id") or "").strip()
            enabled = bool(body.get("enabled"))
            with ENGINE.lock:
                if pid not in ENGINE.settings["presets"]:
                    self._send_json({"ok": False, "error": "未知预设开关"}, 400)
                    return
                ENGINE.settings["presets"][pid] = enabled
                if pid == "large_traffic_alerts":
                    ENGINE.traffic_alert_windows.clear()
                if pid == "automatic_node_failover":
                    ENGINE.node_health = {}
                    ENGINE.node_failure_key = None
                local_only = pid in ("large_traffic_alerts", "automatic_node_failover")
                if local_only:
                    ENGINE._save_settings()
            reloaded = None if local_only else ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/add_domain":
            dom = (body.get("domain") or "").strip().lower()
            pol = (body.get("policy") or "DIRECT").strip().upper()
            note = (body.get("note") or "").strip()
            dom = re.sub(r"^https?://", "", dom).split("/")[0].lstrip("*.")
            if not public_domain(dom) or pol not in ("DIRECT", "PROXY"):
                self._send_json({"ok": False, "error": "请输入有效的域名（如 bilibili.com 或 huggingface.co）"}, 400)
                return
            with ENGINE.lock:
                ENGINE.settings["custom_domains"] = [
                    d for d in ENGINE.settings["custom_domains"] if d.get("domain") != dom
                ]
                ENGINE.settings["custom_domains"].insert(0, {"domain": dom, "policy": pol, "note": note})
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/remove_domain":
            dom = (body.get("domain") or "").strip().lower()
            with ENGINE.lock:
                ENGINE.settings["custom_domains"] = [
                    d for d in ENGINE.settings["custom_domains"] if d.get("domain") != dom
                ]
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/fix_warning":
            ok = ENGINE.execute_quick_fix(body.get("action") or {})
            ENGINE.poll_once()
            self._send_json({"ok": ok, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/switch_group":
            grp = (body.get("group") or "").strip()
            node = (body.get("node") or "").strip()
            ok = ENGINE.execute_quick_fix({"type": "switch_group_node", "group": grp, "node": node})
            ENGINE.poll_once()
            self._send_json({"ok": ok, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/reset_stats":
            ENGINE.reset_traffic_stats()
            self._send_json({"ok": True, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/rescan_apps":
            ENGINE.scan_installed_apps()
            self._send_json({"ok": True, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/restore_defaults":
            restored = ENGINE.restore_original_clash_verge()
            self._send_json({"ok": restored, "state": ENGINE.get_state_snapshot(), "error": ENGINE.rules_error})

        elif parsed.path == "/api/set_throttle_config":
            needs_reload = False
            needs_wifi_probe = False
            with ENGINE.lock:
                tcfg = ENGINE.settings.setdefault("throttle", {})
                if "enabled" in body:
                    tcfg["enabled"] = bool(body["enabled"])
                    needs_reload = True
                    needs_wifi_probe = True
                if "sleep_full_speed" in body:
                    tcfg["sleep_full_speed"] = bool(body["sleep_full_speed"])
                if "mode" in body and body["mode"] in ("auto", "manual"):
                    tcfg["mode"] = body["mode"]
                    needs_wifi_probe = True
                if "isp_max_mbs" in body:
                    try:
                        val = float(body["isp_max_mbs"])
                        tcfg["isp_max_mbs"] = max(0.0, min(2000.0, val))
                        needs_wifi_probe = True
                    except (TypeError, ValueError):
                        pass
                if "manual_limit_mbs" in body:
                    try:
                        val = float(body["manual_limit_mbs"])
                        tcfg["manual_limit_mbs"] = max(0.5, min(2000.0, val))
                    except (TypeError, ValueError):
                        pass
                if "auto_include_downloaders" in body and type(body["auto_include_downloaders"]) is bool:
                    tcfg["auto_include_downloaders"] = body["auto_include_downloaders"]
                    needs_reload = True
                ENGINE._save_settings()
            ENGINE.run_throttle_cycle(force_wifi=needs_wifi_probe)
            reloaded = ENGINE.apply_to_clash_verge() if needs_reload else True
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        elif parsed.path == "/api/toggle_app_throttle":
            key = (body.get("key") or "").strip()
            enabled = bool(body.get("enabled"))
            if not key:
                self._send_json({"ok": False, "error": "缺少软件标识"}, 400)
                return
            with ENGINE.lock:
                tcfg = ENGINE.settings.setdefault("throttle", {})
                tcfg.setdefault("apps", {})[key] = enabled
                if enabled and not tcfg.get("enabled"):
                    tcfg["enabled"] = True
                ENGINE._save_settings()
            ENGINE.run_throttle_cycle(force_wifi=False)
            reloaded = ENGINE.apply_to_clash_verge()
            self._send_json({"ok": True, "hot_reloaded": reloaded, "state": ENGINE.get_state_snapshot()})

        else:
            self._send_json({"ok": False, "error": "Not found"}, 404)


def main():
    global CV_DIR, DATA_DIR, SETTINGS_FILE, STATS_FILE, CONTROLLER_SOCKET, CONTROLLER_PORT, ENGINE
    if not WINDOWS:
        try:
            import resource
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            target = min(16384, hard) if hard > 0 else 16384
            if soft < target:
                resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="启动 Clash 分流与流量管家")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--clash-dir", type=Path, default=CV_DIR)
    controller = parser.add_mutually_exclusive_group()
    controller.add_argument("--controller-socket", type=Path, help="使用指定的本机 Mihomo Unix socket（macOS）")
    controller.add_argument("--controller-port", type=int, help="检查 Clash 配置中的本机 HTTP 控制端口是否匹配")
    parser.add_argument("--open", action="store_true", help="启动后用默认浏览器打开面板")
    args = parser.parse_args()
    if sys.platform not in ("darwin", "win32"):
        parser.error("此版本需要 Windows 或 macOS")
    if WINDOWS and args.controller_socket:
        parser.error("Windows 请使用 Clash 的本机 HTTP 外部控制接口")
    if args.controller_port is not None and not 0 < args.controller_port < 65536:
        parser.error("控制端口须在 1 到 65535 之间")
    if not 1024 <= args.port <= 65535:
        parser.error("端口须在 1024 到 65535 之间")
    url = f"http://{HOST}:{args.port}/"
    try:
        server = ThreadedHTTPServer((HOST, args.port), RequestHandler)
    except OSError as exc:
        try:
            connection = http.client.HTTPConnection(HOST, args.port, timeout=1)
            try:
                connection.request("GET", "/api/ping")
                response = connection.getresponse()
                same = response.status == 200 and json.load(response).get("app") == APP_ID
            finally:
                connection.close()
        except (OSError, ValueError, AttributeError, http.client.HTTPException, TypeError):
            same = False
        if same:
            print(f"管家已运行：{url}", flush=True)
            if args.open:
                webbrowser.open(url)
            return
        parser.exit(1, f"无法绑定端口 {args.port}：{exc.strerror}。请用 --port 指定空闲端口。\n")

    CV_DIR = args.clash_dir.expanduser().resolve()
    CONTROLLER_SOCKET = args.controller_socket.expanduser() if args.controller_socket else None
    CONTROLLER_PORT = args.controller_port
    DATA_DIR = args.data_dir.expanduser().resolve()
    SETTINGS_FILE = DATA_DIR / "settings.json"
    STATS_FILE = DATA_DIR / "traffic_stats.json"
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with server:
        ENGINE = SmartControllerEngine()
        threading.Thread(target=background_poller, daemon=True).start()
        threading.Thread(target=autopilot_worker, daemon=True).start()
        threading.Thread(target=node_health_worker, daemon=True).start()
        threading.Thread(target=throttle_worker, daemon=True).start()
        print(f"流量管家：{url}（Ctrl+C 停止）", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            ENGINE._save_stats()


if __name__ == "__main__":
    main()
