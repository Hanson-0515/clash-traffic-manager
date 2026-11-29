"""Windows networking and notification helpers, using the stock PowerShell modules."""

import ipaddress
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess

IP_UNICAST_IF = 31
CREATE_NO_WINDOW = 0x08000000

ADAPTER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$physical = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | ForEach-Object ifIndex)
$metrics = @{}
Get-NetIPInterface -AddressFamily IPv4 | ForEach-Object { $metrics[[int]$_.InterfaceIndex] = $_.InterfaceMetric }
$route = Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' |
    Where-Object { ([int]$_.InterfaceIndex -in $physical) -and $_.NextHop -ne '0.0.0.0' } |
    Sort-Object @{Expression={ $_.RouteMetric + $metrics[[int]$_.InterfaceIndex] }}, InterfaceIndex |
    Select-Object -First 1
if ($null -ne $route) {
    $config = Get-NetIPConfiguration -InterfaceIndex $route.InterfaceIndex
    $profile = Get-NetConnectionProfile -InterfaceIndex $route.InterfaceIndex -ErrorAction SilentlyContinue
    [pscustomobject]@{
        index = [int]$route.InterfaceIndex
        addresses = (@($config.IPv4Address.IPAddress) | Sort-Object) -join ','
        gateway = $route.NextHop
        profile = (@($profile.Name) | Sort-Object) -join ','
    } | ConvertTo-Json -Compress
}
"""

BALLOON_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000, 'Clash Traffic Manager', $env:CTM_ALERT_TEXT, [System.Windows.Forms.ToolTipIcon]::Info)
    for ($i = 0; $i -lt 50; $i++) {
        [System.Windows.Forms.Application]::DoEvents()
        Start-Sleep -Milliseconds 100
    }
} finally {
    $icon.Visible = $false
    $icon.Dispose()
}
"""


def powershell_args(script):
    windows = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    shell = windows / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return [
        str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); " + script,
    ]


def powershell(script, timeout, extra_env=None):
    result = subprocess.run(
        powershell_args(script), capture_output=True, check=True, timeout=timeout,
        encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW,
        env={**os.environ, **extra_env} if extra_env else None,
    )
    return result.stdout.strip().lstrip("\ufeff")


def active_network(run=powershell):
    try:
        info = json.loads(run(ADAPTER_SCRIPT, 8))
        index = int(info["index"])
        addresses = tuple(a.strip() for a in info["addresses"].split(",") if a.strip())
        if index > 0 and addresses and ipaddress.IPv4Address(info["gateway"]):
            for address in addresses:
                ipaddress.IPv4Address(address)
            return (index, addresses, info["gateway"], info["profile"])
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        pass
    return ()


def public_ipv4(domain, run=powershell):
    answers = run(
        "(Resolve-DnsName -Name $env:CTM_PROBE_HOST -Type A -DnsOnly -ErrorAction Stop).IPAddress",
        5, {"CTM_PROBE_HOST": domain},
    )
    for value in answers.splitlines():
        try:
            address = ipaddress.IPv4Address(value.strip())
            if address.is_global and not address.is_multicast and not address.is_reserved:
                return str(address)
        except ValueError:
            continue
    return ""


def executable_name(value):
    name = PureWindowsPath(value.strip().strip('"')).name.lower()
    if not name or any(ord(c) < 32 for c in name) or "," in name:
        return ""
    return name if name.endswith(".exe") else name + ".exe"


def running_processes(run=powershell):
    try:
        output = run("Get-Process | Select-Object -ExpandProperty ProcessName | Sort-Object -Unique", 5)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {name for line in output.splitlines() if (name := executable_name(line))}


def show_notification(text):
    return subprocess.Popen(
        powershell_args(BALLOON_SCRIPT), creationflags=CREATE_NO_WINDOW,
        env={**os.environ, "CTM_ALERT_TEXT": text},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
