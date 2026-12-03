#!/usr/bin/env python3
"""Exercise an isolated dashboard against a fake local Mihomo controller."""
import http.client
import http.server
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

APP = Path(__file__).resolve().parents[1] / "scripts" / "server.py"
sys.path.insert(0, str(APP.parent))
import server as manager
import windows_support

SOURCE = """mode: rule
tun:
  enable: true
  stack: mixed
rules:
  - DOMAIN-SUFFIX,keep.example.com,DIRECT
  - MATCH,DIRECT
"""
PROXIES = {
    "Main": {"type": "Selector", "now": "JP", "all": ["JP"]},
    "JP": {"type": "Vless"},
}


class FakeMihomo(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.headers.get("Authorization") == "Bearer fixture-secret"
        fixtures = {
            "/version": {"version": "test"},
            "/configs": {"mode": "rule", "tun": {"enable": False}},
            "/proxies": {"proxies": PROXIES},
            "/connections": {"connections": [{
                "id": "download-1", "download": 1048576, "upload": 10,
                "chains": ["JP"], "metadata": {
                    "host": "keep.example.com", "processPath": r"C:\Program Files\Chrome\CHROME.EXE",
                },
            }]},
            "/rules": {"rules": []},
        }
        if self.path not in fixtures:
            self.send_error(404)
            return
        payload = json.dumps(fixtures[self.path]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_PATCH(self):
        self.server.unexpected_patch = True
        self.send_error(400)

    def do_PUT(self):
        assert self.headers.get("Authorization") == "Bearer fixture-secret"
        payload = json.loads(
            self.rfile.read(int(self.headers["Content-Length"]))
        )
        assert self.path == "/configs?force=true"
        self.server.attempts.append(payload["payload"])
        self.send_response(400 if self.server.reject else 204)
        self.end_headers()


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def smoke():
    assert windows_support.executable_name(r"C:\Program Files\App\CHROME.EXE") == "chrome.exe"
    assert windows_support.active_network(lambda command, timeout: '{"index":9,"addresses":"192.168.1.9","gateway":"192.168.1.1","profile":"Fixture"}') == (
        9, ("192.168.1.9",), "192.168.1.1", "Fixture",
    )
    assert windows_support.active_network(lambda command, timeout: "") == ()
    assert windows_support.public_ipv4("example.com", lambda *args: "198.18.0.1\n127.0.0.1\n93.184.216.34") == "93.184.216.34"
    transform = manager.SmartControllerEngine._transform_clash_verge_yaml
    assert '"DOMAIN,test.example.com,DIRECT"' in transform(
        "mode: rule\nrules: []\n", ["DOMAIN,test.example.com,DIRECT"], False, "rule", False
    )
    assert '- MATCH,DIRECT' in transform(SOURCE, [], False, "rule", False)
    assert '"MATCH,DIRECT"' in transform(SOURCE.replace('MATCH,DIRECT','MATCH,Main'), [], True, "rule", False)
    with tempfile.TemporaryDirectory(prefix="ctm-") as temp:
        root = Path(temp)
        config = root / "clash"
        config.mkdir()
        profile = config / "clash-verge.yaml"
        profiles = config / "profiles"
        profiles.mkdir()
        (profiles / "Script.js").write_text("// user script")
        (profiles / "Merge.yaml").write_text("foo: bar")
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeMihomo) as fake:
            controller_port = fake.server_port
            profile_source = SOURCE + f"external-controller: '127.0.0.1:{controller_port}'\nsecret: 'fixture-secret'\n"
            profile.write_text(profile_source, encoding="utf-8")
            fake.attempts = []
            fake.reject = False
            fake.unexpected_patch = False
            thread = threading.Thread(target=fake.serve_forever, daemon=True)
            thread.start()
            port = free_port()
            local = f"http://127.0.0.1:{port}"
            if sys.platform == "win32":
                startup = [str(APP)]
            else:
                startup = ["-c", (
                    "import sys;"
                    f"sys.path.insert(0,{str(APP.parent)!r});"
                    "import server;server.WINDOWS=True;"
                    "server.windows_support.running_processes=lambda:{'chrome.exe'};"
                    "server.main()"
                )]
            command = [
                sys.executable, "-B", *startup, "--port", str(port),
                "--clash-dir", str(config), "--data-dir", str(root / "data"),
                "--controller-port", str(controller_port),
            ]
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def request(path, body=None, origin=local, host=None):
                headers = {"Content-Type": "application/json", "Origin": origin}
                if host:
                    headers["Host"] = host
                data = json.dumps(body).encode() if body is not None else None
                req = urllib.request.Request(local + path, data=data, headers=headers)
                try:
                    with opener.open(req, timeout=5) as response:
                        return response.status, json.load(response)
                except urllib.error.HTTPError as exc:
                    return exc.code, json.load(exc)

            try:
                for _ in range(40):
                    try:
                        _, state = request("/api/state")
                        if state["connected"]:
                            break
                    except OSError:
                        pass
                    time.sleep(.1)
                else:
                    raise AssertionError("panel failed to start")
                assert request("/api/ping")[1]["app"] == "clash-traffic-manager"
                assert state["totals"]["clash_dl"] == 1048576
                assert state["platform"] == "windows"
                assert any(item["key"] == "proc:chrome.exe" for item in state["traffic_items"])
                assert not fake.attempts and not fake.unexpected_patch
                duplicate = subprocess.run(command, capture_output=True, timeout=5)
                assert duplicate.returncode == 0 and "管家已运行" in duplicate.stdout.decode()

                assert request("/api/state", host=f"foreign.example:{port}")[0] == 403
                assert request("/api/reset_stats", {}, origin="https://foreign.example")[0] == 403
                assert request("/api/reset_stats", [1])[0] == 400
                assert request("/api/set_preset", {"preset_id": "apple_direct", "enabled": "true"})[0] == 400
                assert request("/api/add_domain", {"domain": "bad.example.com,PROXY", "policy": "DIRECT"})[0] == 400
                assert not fake.attempts

                throttle_status, throttle_state = request("/api/set_throttle_config", {
                    "mode": "manual", "manual_limit_mbs": 2.5, "isp_max_mbs": 20,
                })
                assert throttle_status == 200 and throttle_state["ok"], (throttle_status, throttle_state)
                assert throttle_state["state"]["throttle"]["manual_limit_mbs"] == 2.5
                assert throttle_state["state"]["throttle"]["isp_max_mbs"] == 20
                assert request("/api/set_throttle_config", {"manual_limit_mbs": float("inf")})[0] == 400
                assert request("/api/reset_stats", {"manual_limit_mbs": 2.5})[0] == 400

                _, added = request("/api/add_domain", {"domain": "cdn.example.com", "policy": "DIRECT"})
                assert added["hot_reloaded"]
                result = fake.attempts[-1]
                assert 'enable: false' in result
                assert '"DOMAIN-SUFFIX,cdn.example.com,DIRECT"' in result
                assert 'DOMAIN-SUFFIX,keep.example.com,DIRECT' in result and 'MATCH,DIRECT' in result

                _, manual = request("/api/set_app_policy", {"key": "proc:chrome.exe", "policy": "DIRECT"})
                assert manual["hot_reloaded"]
                quoted_rules = [
                    json.loads(line.strip()[2:])
                    for line in fake.attempts[-1].splitlines()
                    if line.strip().startswith('- "')
                ]
                assert r"PROCESS-NAME-REGEX,(?i)^chrome\.exe$,DIRECT" in quoted_rules

                fake.reject = True
                _, failed = request("/api/restore_defaults", {})
                assert not failed["ok"] and failed["state"]["active_rule_count"] == 2
                assert failed["state"]["custom_domains"][0]["domain"] == "cdn.example.com"
                fake.reject = False
                _, restored = request("/api/restore_defaults", {})
                assert restored["ok"] and not restored["state"]["custom_domains"]
                assert 'cdn.example.com' not in fake.attempts[-1]
                assert profile.read_text(encoding="utf-8") == profile_source
                assert (profiles / "Script.js").read_text() == "// user script"
                assert (profiles / "Merge.yaml").read_text() == "foo: bar"
            finally:
                process.terminate()
                output, errors = process.communicate(timeout=10)
                if process.returncode not in (-15, 0, 1):
                    print(output.decode(errors="replace"), errors.decode(errors="replace"), file=sys.stderr)
                fake.shutdown()
                thread.join(timeout=2)
    print("Smoke passed: Windows backend, authenticated local HTTP, process names, rule replay, rollback and preserved profile.")


if __name__ == "__main__":
    smoke()
