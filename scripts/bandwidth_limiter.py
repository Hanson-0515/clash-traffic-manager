"""Cross-platform local SOCKS5 bandwidth limiter and Wi-Fi-adaptive media-priority controller."""

import ipaddress
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time

WINDOWS = sys.platform == "win32"
IP_BOUND_IF_MACOS = 25
IPV6_BOUND_IF_MACOS = 125
IP_UNICAST_IF_WIN = 31

THROTTLE_PROXY_NAME = "CTM-限速直连"

DEFAULT_DOWNLOAD_PROCS = {
    "baidunetdiskhost",
    "baidunetdisk",
    "baidunetdisk.exe",
    "baidunetdiskhost.exe",
    "thunder",
    "thunder.exe",
    "downloadsdkserver.exe",
    "quarkclouddrive",
    "quarkclouddrive.exe",
    "adrive",
    "adrive.exe",
    "steam_osx",
    "steam.exe",
    "qbittorrent",
    "qbittorrent.exe",
    "transmission",
    "motrix",
    "motrix.exe",
    "aria2c",
    "aria2c.exe",
    "idman.exe",
    "ndm",
    "neatdm.exe",
    "fdm",
    "fdm.exe",
}

MEDIA_PROCS = {
    "neteasemusic",
    "cloudmusic.exe",
    "qqmusic",
    "qqmusic.exe",
    "kugou",
    "kugou.exe",
    "kuwo",
    "kuwo.exe",
    "music",
    "spotify",
    "spotify.exe",
    "bilibili",
    "bilibili.exe",
    "哔哩哔哩",
    "哔哩哔哩 helper",
    "抖音",
    "抖音 helper",
    "douyin",
    "douyin.exe",
    "iqiyi",
    "qiyi",
    "qyclient.exe",
    "爱奇艺",
    "qqlive",
    "qqlive.exe",
    "腾讯视频",
    "youku",
    "youkumedia.exe",
    "优酷",
    "mangotv",
    "iina",
    "vlc",
    "vlc.exe",
    "potplayermini64.exe",
    "potplayermini.exe",
}

MEDIA_HOST_KEYWORDS = (
    "bilivideo.com",
    "bilibili.com",
    "biliapi.net",
    "douyinvod.com",
    "douyinpic.com",
    "douyin.com",
    "music.163.com",
    "music.126.net",
    "qqmusic.qq.com",
    "stream.qqmusic.qq.com",
    "y.qq.com",
    "kugou.com",
    "kuwo.cn",
    "spotify.com",
    "scdn.co",
    "googlevideo.com",
    "youtube.com",
    "iqiyi.com",
    "qy.net",
    "v.qq.com",
    "video.qq.com",
    "youku.com",
    "mgtv.com",
    "apple.com/music",
)


def is_default_download_item(key: str, name: str = "") -> bool:
    low_key = (key or "").lower()
    low_name = (name or "").lower()
    if low_key.startswith("proc:"):
        proc = low_key[5:]
        if proc in DEFAULT_DOWNLOAD_PROCS:
            return True
    if low_key.startswith("app:"):
        base = os.path.basename(low_key[4:]).replace(".app", "")
        if base in DEFAULT_DOWNLOAD_PROCS or "baidunetdisk" in base or "thunder" in base:
            return True
    for kw in ("百度网盘", "baidunetdisk", "迅雷", "thunder", "夸克网盘", "阿里云盘", "qbittorrent", "transmission", "motrix", "aria2"):
        if kw in low_name or kw in low_key:
            return True
    return False


def is_media_active_in_connections(conns: list, item_speeds: dict) -> tuple:
    """Return (is_active: bool, active_labels: list[str])."""
    labels = []
    seen = set()
    for c in conns or []:
        meta = c.get("metadata") or {}
        proc = (meta.get("process") or "").strip()
        proc_low = proc.lower()
        host = (meta.get("host") or "").strip().lower()
        dl = int(c.get("download") or 0)
        is_media_proc = any(mp in proc_low for mp in MEDIA_PROCS) if proc_low else False
        is_media_host = any(kw in host for kw in MEDIA_HOST_KEYWORDS) if host else False
        if (is_media_proc or is_media_host) and dl > 4096:
            label = proc or host
            if label and label not in seen:
                seen.add(label)
                labels.append(label)
    for key, spd in (item_speeds or {}).items():
        if (spd.get("dl", 0) + spd.get("ul", 0)) < 16384:
            continue
        low = key.lower()
        if any(mp in low for mp in MEDIA_PROCS):
            short = key.split(":", 1)[-1]
            if short not in seen:
                seen.add(short)
                labels.append(short)
    return (bool(labels), labels[:4])


class TokenBucket:
    """Thread-safe reservation-based rate limiter (bytes/sec, 0 = unlimited).

    Avoids multi-thread token starvation/livelock under 500+ concurrent connections:
    each call atomically reserves its exact time slice in O(1) without discarding tokens.
    """

    def __init__(self, rate_bps: float = 0.0):
        self._lock = threading.Lock()
        self._rate = max(0.0, float(rate_bps))
        self._next_free = time.monotonic()

    def set_rate(self, rate_bps: float):
        with self._lock:
            new_rate = max(0.0, float(rate_bps))
            if abs(new_rate - self._rate) < 1.0:
                return
            now = time.monotonic()
            old_rate = self._rate
            self._rate = new_rate
            if new_rate <= 0 or self._next_free < now:
                self._next_free = now
            elif old_rate > 0 and new_rate > old_rate:
                # Scale remaining wait down proportionally when limit is raised
                rem = self._next_free - now
                self._next_free = now + min(0.25, rem * (old_rate / new_rate))

    def get_rate(self) -> float:
        with self._lock:
            return self._rate

    def consume(self, n_bytes: int, stop_event: threading.Event = None):
        if n_bytes <= 0:
            return
        with self._lock:
            rate = self._rate
            if rate <= 0:
                return
            now = time.monotonic()
            # Keep burst small (~80ms) to avoid 2.4GHz Wi-Fi bufferbloat spikes
            burst_floor = now - 0.08
            if self._next_free < burst_floor:
                self._next_free = burst_floor
            self._next_free += n_bytes / rate
            target = self._next_free
        # Wait until our exact reserved slot (never cap total wait or 200+ threads blow past limit!)
        while True:
            if stop_event and stop_event.is_set():
                return
            rem = target - time.monotonic()
            if rem <= 0.001:
                return
            cur_rate = self.get_rate()
            if cur_rate <= 0:
                return
            sleep_for = min(rem, 0.2)
            if stop_event:
                stop_event.wait(sleep_for)
            else:
                time.sleep(sleep_for)


class LocalThrottleProxy:
    """Lightweight local SOCKS5 TCP proxy with live-adjustable token-bucket throttling."""

    def __init__(self, preferred_port: int = 17899, get_physical_iface=None):
        self.preferred_port = preferred_port
        self.get_physical_iface = get_physical_iface
        self.port = 0
        self.dl_bucket = TokenBucket(0.0)
        self.ul_bucket = TokenBucket(0.0)
        self._stop = threading.Event()
        self._sock = None
        self._accept_thread = None
        self._stats_lock = threading.Lock()
        self.active_conns = 0
        self.total_dl = 0
        self.total_ul = 0
        self._last_sample_ts = time.monotonic()
        self._last_sample_dl = 0
        self._last_sample_ul = 0
        self.current_dl_bps = 0.0
        self.current_ul_bps = 0.0
        self._running = False
        self._dns_lock = threading.Lock()
        self._dns_cache = {}

    def start(self) -> int:
        if self._running and self.port:
            return self.port
        self._stop.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", self.preferred_port))
        except OSError:
            srv.bind(("127.0.0.1", 0))
        srv.listen(256)
        srv.settimeout(1.0)
        self._sock = srv
        self.port = srv.getsockname()[1]
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        return self.port

    def stop(self):
        self._stop.set()
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def set_rate(self, dl_bytes_per_sec: float, ul_bytes_per_sec: float = 0.0):
        self.dl_bucket.set_rate(dl_bytes_per_sec)
        self.ul_bucket.set_rate(ul_bytes_per_sec)

    def sample_speeds(self) -> tuple:
        with self._stats_lock:
            now = time.monotonic()
            dt = max(0.2, now - self._last_sample_ts)
            if now - self._last_sample_ts >= 0.8:
                self.current_dl_bps = max(0.0, (self.total_dl - self._last_sample_dl) / dt)
                self.current_ul_bps = max(0.0, (self.total_ul - self._last_sample_ul) / dt)
                self._last_sample_ts = now
                self._last_sample_dl = self.total_dl
                self._last_sample_ul = self.total_ul
            return (self.current_dl_bps, self.current_ul_bps, self.active_conns)

    def _accept_loop(self):
        while not self._stop.is_set() and self._sock:
            try:
                client, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if self._stop.is_set() or getattr(exc, "errno", None) == 9:  # EBADF
                    break
                time.sleep(0.05)
                continue
            t = threading.Thread(target=self._handle_client, args=(client,), daemon=True)
            t.start()

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        chunks = []
        remaining = n
        while remaining > 0:
            data = sock.recv(remaining)
            if not data:
                raise EOFError("unexpected EOF")
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks)

    @staticmethod
    def _is_fake_ip(ip_str: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip_str)
            return addr.version == 4 and addr in ipaddress.IPv4Network("198.18.0.0/15")
        except ValueError:
            return False

    def _resolve_real_ipv4(self, host: str, iface_name, win_if_idx: int) -> list:
        """Resolve real IPv4 via physical interface UDP DNS to bypass Clash TUN Fake-IP (198.18.0.0/15)."""
        now = time.monotonic()
        with self._dns_lock:
            cached = self._dns_cache.get(host)
            if cached and cached[1] > now:
                return list(cached[0])

        labels = [p.encode("idna") for p in host.strip(".").split(".") if p]
        if not labels:
            return []
        txid = int(time.monotonic() * 1000000) & 0xFFFF
        qname = b"".join(bytes([len(lb)]) + lb for lb in labels) + b"\x00"
        query = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)

        ips = []
        for dns_ip in ("223.5.5.5", "119.29.29.29", "8.8.8.8"):
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.settimeout(2.0)
            try:
                if not WINDOWS and iface_name and hasattr(socket, "if_nametoindex"):
                    try:
                        idx = socket.if_nametoindex(iface_name)
                        u.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF_MACOS, struct.pack("I", idx))
                    except OSError:
                        pass
                elif WINDOWS and win_if_idx > 0:
                    try:
                        u.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF_WIN, socket.htonl(win_if_idx))
                    except OSError:
                        pass
                u.sendto(query, (dns_ip, 53))
                resp, _ = u.recvfrom(1500)
                if len(resp) < 12 or struct.unpack("!H", resp[:2])[0] != txid:
                    continue
                qdcount, ancount = struct.unpack("!HH", resp[4:8])
                off = 12
                for _ in range(qdcount):
                    while off < len(resp) and resp[off] != 0:
                        if (resp[off] & 0xC0) == 0xC0:
                            off += 2
                            break
                        off += 1 + resp[off]
                    else:
                        off += 1
                    off += 4
                for _ in range(ancount):
                    if off >= len(resp):
                        break
                    if (resp[off] & 0xC0) == 0xC0:
                        off += 2
                    else:
                        while off < len(resp) and resp[off] != 0:
                            off += 1 + resp[off]
                        off += 1
                    if off + 10 > len(resp):
                        break
                    rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", resp[off:off + 10])
                    off += 10
                    if rtype == 1 and rclass == 1 and rdlen == 4 and off + 4 <= len(resp):
                        ip_s = socket.inet_ntop(socket.AF_INET, resp[off:off + 4])
                        if not self._is_fake_ip(ip_s) and ip_s not in ips:
                            ips.append(ip_s)
                    off += rdlen
                if ips:
                    break
            except OSError:
                continue
            finally:
                try:
                    u.close()
                except OSError:
                    pass

        if ips:
            with self._dns_lock:
                if len(self._dns_cache) > 512:
                    self._dns_cache.clear()
                self._dns_cache[host] = (list(ips), now + 60.0)
        return ips

    def _dial_direct(self, host: str, port: int) -> socket.socket:
        """Connect directly to target, binding to physical interface when possible to avoid TUN loops."""
        last_err = None
        iface_name = None
        win_if_idx = 0
        if self.get_physical_iface:
            try:
                res = self.get_physical_iface()
                if isinstance(res, str):
                    iface_name = res
                elif isinstance(res, int):
                    win_if_idx = res
            except Exception:
                pass

        is_literal_ip = False
        try:
            ipaddress.ip_address(host)
            is_literal_ip = True
        except ValueError:
            pass

        infos = []
        if is_literal_ip:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        else:
            try:
                raw_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                infos = [it for it in raw_infos if not self._is_fake_ip(it[4][0])]
            except OSError:
                infos = []
            if not infos:
                real_ips = self._resolve_real_ipv4(host, iface_name, win_if_idx)
                infos = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip_s, port)) for ip_s in real_ips]
            if not infos:
                raise OSError(f"DNS resolve failed for {host}")
        for family, socktype, proto, _, sockaddr in infos:
            s = socket.socket(family, socktype, proto)
            s.settimeout(12.0)
            try:
                if not WINDOWS and iface_name and hasattr(socket, "if_nametoindex"):
                    try:
                        idx = socket.if_nametoindex(iface_name)
                        if family == socket.AF_INET:
                            s.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF_MACOS, struct.pack("I", idx))
                        elif family == socket.AF_INET6:
                            s.setsockopt(socket.IPPROTO_IPV6, IPV6_BOUND_IF_MACOS, struct.pack("I", idx))
                    except OSError:
                        pass
                elif WINDOWS and win_if_idx > 0 and family == socket.AF_INET:
                    try:
                        s.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF_WIN, socket.htonl(win_if_idx))
                    except OSError:
                        pass
                s.connect(sockaddr)
                s.settimeout(60.0)
                return s
            except OSError as exc:
                last_err = exc
                try:
                    s.close()
                except OSError:
                    pass
        raise last_err or OSError("connect failed")

    def _pipe(self, src: socket.socket, dst: socket.socket, bucket: TokenBucket, is_download: bool):
        idle_rounds = 0
        try:
            while not self._stop.is_set():
                bufsize = 8192 if bucket.get_rate() > 0 else 32768
                try:
                    data = src.recv(bufsize)
                except socket.timeout:
                    idle_rounds += 1
                    if idle_rounds >= 3:  # 3 * 60s = 180s idle timeout
                        break
                    continue
                if not data:
                    break
                idle_rounds = 0
                bucket.consume(len(data), self._stop)
                dst.sendall(data)
                with self._stats_lock:
                    if is_download:
                        self.total_dl += len(data)
                    else:
                        self.total_ul += len(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _handle_client(self, client: socket.socket):
        remote = None
        counted = False
        try:
            client.settimeout(10.0)
            ver_nmethods = self._recv_exact(client, 2)
            if ver_nmethods[0] != 5:
                return
            nmethods = ver_nmethods[1]
            self._recv_exact(client, nmethods)
            client.sendall(b"\x05\x00")

            header = self._recv_exact(client, 4)
            if header[0] != 5 or header[1] != 1:
                client.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            atyp = header[3]
            if atyp == 1:
                addr = socket.inet_ntop(socket.AF_INET, self._recv_exact(client, 4))
            elif atyp == 3:
                alen = self._recv_exact(client, 1)[0]
                addr = self._recv_exact(client, alen).decode("utf-8", errors="ignore")
            elif atyp == 4:
                addr = socket.inet_ntop(socket.AF_INET6, self._recv_exact(client, 16))
            else:
                client.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            port = struct.unpack("!H", self._recv_exact(client, 2))[0]

            try:
                remote = self._dial_direct(addr, port)
            except OSError:
                client.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                return

            client.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            client.settimeout(60.0)
            with self._stats_lock:
                self.active_conns += 1
                counted = True

            t_up = threading.Thread(
                target=self._pipe, args=(client, remote, self.ul_bucket, False), daemon=True
            )
            t_up.start()
            self._pipe(remote, client, self.dl_bucket, True)
            t_up.join(timeout=2.0)
        except (OSError, EOFError):
            pass
        finally:
            if counted:
                with self._stats_lock:
                    self.active_conns = max(0, self.active_conns - 1)
            for s in (remote, client):
                if s:
                    try:
                        s.close()
                    except OSError:
                        pass


def probe_wifi_link_info() -> dict:
    """Detect current Wi-Fi band, PHY mode, link rate (Mbps), and estimated TCP max speed (MB/s)."""
    info = {
        "band": "",
        "phy_mode": "",
        "tx_rate_mbps": 0.0,
        "wifi_effective_mbs": 0.0,
        "signal_dbm": None,
        "gateway": "",
    }
    if WINDOWS:
        try:
            out = subprocess.check_output(
                ["netsh", "wlan", "show", "interfaces"],
                timeout=4,
                creationflags=0x08000000,
            ).decode("utf-8", errors="replace")
            rx = re.search(r"(?:Receive rate|接收速率)\s*\(Mbps\)\s*:\s*([0-9.]+)", out, re.I)
            tx = re.search(r"(?:Transmit rate|传输速率)\s*\(Mbps\)\s*:\s*([0-9.]+)", out, re.I)
            radio = re.search(r"(?:Radio type|无线电类型)\s*:\s*(.+)", out, re.I)
            ch = re.search(r"(?:Channel|信道)\s*:\s*(\d+)", out, re.I)
            rates = [float(m.group(1)) for m in (rx, tx) if m]
            rate = max(rates) if rates else 0.0
            if radio:
                info["phy_mode"] = radio.group(1).strip()
            if ch:
                ch_num = int(ch.group(1))
                info["band"] = "5GHz" if ch_num >= 36 else "2.4GHz"
            if rate > 0:
                info["tx_rate_mbps"] = round(rate, 1)
                eff = 0.62 if info["band"] == "5GHz" else 0.55
                info["wifi_effective_mbs"] = round(rate * eff / 8.0, 2)
        except Exception:
            pass
        return info

    # macOS: system_profiler SPAirPortDataType works without sudo
    try:
        out = subprocess.check_output(
            ["/usr/sbin/system_profiler", "SPAirPortDataType"],
            timeout=12,
        ).decode("utf-8", errors="replace")
        m_cur = re.search(r"Current Network Information:\s*\n(.*?)(?:\n\s{10}Other Local Wi-Fi Networks:|\n\s{8}\S|\Z)", out, re.S)
        block = m_cur.group(1) if m_cur else out
        m_phy = re.search(r"PHY Mode:\s*(.+)", block)
        m_ch = re.search(r"Channel:\s*(.+)", block)
        m_tx = re.search(r"Transmit Rate:\s*([0-9.]+)", block)
        m_sig = re.search(r"Signal / Noise:\s*(-?\d+)\s*dBm", block)
        if m_phy:
            info["phy_mode"] = m_phy.group(1).strip()
        if m_ch:
            ch_txt = m_ch.group(1).strip()
            if "6GHz" in ch_txt:
                info["band"] = "6GHz"
            elif "5GHz" in ch_txt:
                info["band"] = "5GHz"
            elif "2GHz" in ch_txt:
                info["band"] = "2.4GHz"
        if m_sig:
            info["signal_dbm"] = int(m_sig.group(1))
        if m_tx:
            rate = float(m_tx.group(1))
            info["tx_rate_mbps"] = round(rate, 1)
            eff = 0.62 if info["band"] in ("5GHz", "6GHz") else 0.55
            info["wifi_effective_mbs"] = round(rate * eff / 8.0, 2)
    except Exception:
        pass

    # Prefer physical interface DHCP router (immune to Clash TUN utun routes when switching Wi-Fi/hotspots)
    try:
        nwi = subprocess.check_output(["/usr/sbin/scutil", "--nwi"], timeout=1.5).decode("utf-8", errors="replace")
        ifaces = []
        for line in nwi.splitlines():
            if line.strip().startswith("Network interfaces:"):
                ifaces = [p for p in line.split(":", 1)[1].strip().split() if p.startswith("en")]
                break
        if "en0" not in ifaces:
            ifaces.append("en0")
        for iface in ifaces:
            res = subprocess.run(
                ["/usr/sbin/ipconfig", "getoption", iface, "router"],
                capture_output=True, text=True, timeout=1.2,
            )
            gw = res.stdout.strip() if res.returncode == 0 else ""
            if gw:
                ipaddress.ip_address(gw)
                info["gateway"] = gw
                break
    except Exception:
        pass

    if not info["gateway"]:
        try:
            gw_out = subprocess.check_output(
                ["/sbin/route", "-n", "get", "default"],
                timeout=1.5,
            ).decode("utf-8", errors="replace")
            m_gw = re.search(r"gateway:\s*(\S+)", gw_out)
            if m_gw:
                gw = m_gw.group(1).strip()
                ipaddress.ip_address(gw)
                info["gateway"] = gw
        except Exception:
            pass
    return info


def probe_gateway_rtt(gateway: str) -> tuple:
    """Ping default gateway once; return (rtt_ms: float | None, lost: bool)."""
    if not gateway:
        return (None, False)
    try:
        if WINDOWS:
            cmd = ["ping", "-n", "1", "-w", "1000", gateway]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=2.5, creationflags=0x08000000)
            m = re.search(r"(?:time|时间)[=<]\s*([0-9.]+)\s*ms", res.stdout, re.I)
            if res.returncode == 0 and m:
                return (round(float(m.group(1)), 1), False)
            return (None, True)
        else:
            cmd = ["/sbin/ping", "-c", "1", "-W", "1000", gateway]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=2.5)
            m = re.search(r"time=([0-9.]+)\s*ms", res.stdout)
            if res.returncode == 0 and m:
                return (round(float(m.group(1)), 1), False)
            return (None, True)
    except Exception:
        return (None, True)


def compute_adaptive_target(
    mode: str,
    base_max_mbs: float,
    manual_limit_mbs: float,
    media_active: bool,
    gateway_rtt_ms,
    gateway_lost: bool,
    prev_pct: int,
    band: str = "",
) -> dict:
    """Compute target percentage and MB/s for media-priority Wi-Fi-adaptive throttling."""
    base_max = max(2.0, float(base_max_mbs or 12.0))
    if mode == "manual":
        lim = max(0.5, float(manual_limit_mbs or 10.0))
        pct = min(100, max(5, int(round(lim / base_max * 100))))
        return {
            "pct": pct,
            "limit_mbs": round(lim, 2),
            "reason": f"手动固定限速 {round(lim, 1)} MB/s",
        }

    # Auto mode: choose base download share by Wi-Fi speed tier when media is playing
    if band == "2.4GHz" or base_max < 15.0:
        media_base_pct = 70
    elif base_max < 50.0:
        media_base_pct = 75
    else:
        media_base_pct = 80

    cur_pct = int(prev_pct) if prev_pct else media_base_pct
    congested_severe = gateway_lost or (gateway_rtt_ms is not None and gateway_rtt_ms >= 80.0)
    congested_mild = (not congested_severe) and (gateway_rtt_ms is not None and gateway_rtt_ms >= 45.0)
    healthy = (not gateway_lost) and (gateway_rtt_ms is None or gateway_rtt_ms < 25.0)

    if media_active:
        if congested_severe:
            new_pct = max(10, min(cur_pct, media_base_pct) - 15)
            reason = f"影音播放中且路由器拥塞（{int(gateway_rtt_ms) if gateway_rtt_ms else '丢包'}ms），已主动降速至 {new_pct}%"
        elif congested_mild:
            new_pct = max(15, min(cur_pct, media_base_pct) - 5)
            reason = f"影音播放中且延迟偏高（{int(gateway_rtt_ms)}ms），已微调至 {new_pct}%"
        elif healthy:
            if cur_pct < media_base_pct:
                new_pct = min(media_base_pct, cur_pct + 5)
            else:
                new_pct = media_base_pct
            reason = f"影音优先保护中，按当前 Wi-Fi 速率分配 {new_pct}% 给下载"
        else:
            new_pct = min(cur_pct, media_base_pct)
            reason = f"影音优先保护中，当前分配 {new_pct}% 给下载"
        limit_mbs = max(0.5, round(base_max * new_pct / 100.0, 2))
        return {"pct": new_pct, "limit_mbs": limit_mbs, "reason": reason}

    # Media is NOT active: give bandwidth back to downloads unless router is severely choked
    if congested_severe:
        new_pct = max(50, min(cur_pct, media_base_pct))
        limit_mbs = max(2.0, round(base_max * new_pct / 100.0, 2))
        return {
            "pct": new_pct,
            "limit_mbs": limit_mbs,
            "reason": f"未检测到影音，但路由器拥塞（{int(gateway_rtt_ms) if gateway_rtt_ms else '丢包'}ms），临时限制在 {new_pct}%",
        }
    if cur_pct < 95:
        new_pct = min(100, cur_pct + 10)
    else:
        new_pct = 100
    if new_pct >= 100:
        return {
            "pct": 100,
            "limit_mbs": 0.0,  # 0.0 = unlimited
            "reason": "当前无影音播放且网络通畅，已放开全速下载（100%）",
        }
    limit_mbs = max(2.0, round(base_max * new_pct / 100.0, 2))
    return {
        "pct": new_pct,
        "limit_mbs": limit_mbs,
        "reason": f"影音已停止，正在平滑放开下载速度至 {new_pct}%",
    }
