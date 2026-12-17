"""Native cross-platform background daemon specs & live background condition monitor.

Generates zero-VM native OS background service descriptors for every platform:
- macOS: launchd user agent plist (~/Library/LaunchAgents/org.siri.node.<id>.plist)
- Linux: systemd --user unit (~/.config/systemd/user/siri-node-<id>.service)
- Windows: Task Scheduler XML registration manifest
- Mobile (iOS/Android): Offline-first PWA Service Worker (sw.js)
"""

from __future__ import annotations

import asyncio
import contextlib
import platform
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from pydantic import BaseModel

from siri.node.schema import DeviceConditionSnapshot, PlatformSpec
from siri.provenance import collect_hardware_profile, sha256_bytes

BackgroundServiceKind = Literal[
    "launchd",
    "systemd_user",
    "windows_task",
    "pwa_service_worker",
]


class BackgroundServiceManifest(BaseModel):
    """Deterministic native OS background daemon descriptor with install/uninstall commands."""

    node_id: str
    platform_id: str
    service_kind: BackgroundServiceKind
    service_name: str
    default_install_path: str
    content: str
    content_sha256: str
    install_command: list[str]
    uninstall_command: list[str]
    runs_in_background: bool = True


_PWA_SERVICE_WORKER_JS = """const CACHE_NAME = 'siri-sovereign-node-v12-workspace';
const ASSETS = ['/', '/manifest.json', '/favicon.ico', '/favicon.png', '/logo.jpeg',
  '/live/models.js', '/live/install-model.js', '/live/assets.json',
  '/live/investigation.js', '/live/research-ui.js',
  '/live/attachments.js', '/live/reasoning.js', '/live/followup.js', '/live/personal.js',
  '/live/discovery.js', '/live/analysis.js', '/live/', '/live/device.js',
  '/live/capabilities.js', '/live/capability-panel.js',
  '/live/dictation.js', '/live/messages.js', '/live/messages.css',
  '/live/siri_olm.js', '/live/siri_olm_bg.wasm',
  '/live/capture.js', '/live/audio-worklet.js',
  '/live/efficiency.js', '/live/engine-policy.json',
  '/live/guide.js', '/live/platform.json', '/live/guide-rules.json',
  '/live/workspace.js', '/live/workspace-auth.js', '/live/workspace.css', '/live/sensors.js'];
self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const shell = await caches.open(CACHE_NAME);
    await shell.addAll(ASSETS.map(url => new Request(url, {cache: 'reload'})));
    await self.skipWaiting();
  })());
});
self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    await caches.delete('siri-sovereign-node-v1');
    await caches.delete('siri-sovereign-node-v2');
    await caches.delete('siri-sovereign-node-v3');
    await caches.delete('siri-sovereign-node-v4');
    await caches.delete('siri-sovereign-node-v5');
    await caches.delete('siri-sovereign-node-v6');
    await caches.delete('siri-sovereign-node-v7');
    await caches.delete('siri-sovereign-node-v8');
    await caches.delete('siri-sovereign-node-v9');
    await caches.delete('siri-sovereign-node-v10-messages');
    await self.clients.claim();
  })());
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  const base = new URL('/live/assets/', self.location.href).href;
  if (e.request.method === 'GET' && url.href.startsWith(base)) {
    e.respondWith((async () => {
      const cache = await caches.open('siri-models-' + base);
      return (await cache.match(e.request)) || new Response('', {status:404});
    })());
    return;
  }
  if (e.request.method !== 'GET' || url.origin !== self.location.origin ||
      url.search || !ASSETS.includes(url.pathname)) return;
  e.respondWith(fetch(e.request).catch(async () => {
    const shell = await caches.open(CACHE_NAME);
    return (await shell.match(e.request)) || Response.error();
  }));
});
"""


def infer_service_kind(spec: PlatformSpec) -> BackgroundServiceKind:
    """Resolve the native OS background daemon mechanism for any PlatformSpec."""
    if spec.is_mobile or spec.preferred_runtime == "browser_pwa":
        return "pwa_service_worker"
    os_set = {o.lower() for o in spec.os_names}
    if "darwin" in os_set:
        return "launchd"
    if "windows" in os_set:
        return "windows_task"
    return "systemd_user"


def build_background_service_manifest(
    *,
    node_id: str,
    spec: PlatformSpec,
    host: str = "127.0.0.1",
    port: int = 8420,
    executable_path: str | None = None,
    working_dir: str | None = None,
) -> BackgroundServiceManifest:
    """Generate a valid, ready-to-install native background daemon config for the platform."""
    safe_id = re.sub(r"[^a-zA-Z0-9._-]", "-", node_id)
    kind = infer_service_kind(spec)
    py_exe = executable_path or sys.executable
    cwd = working_dir or str(Path.cwd())

    if kind == "launchd":
        label = f"org.siri.node.{safe_id}"
        plist_path = f"~/Library/LaunchAgents/{label}.plist"
        content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{py_exe}</string>
    <string>-m</string>
    <string>siri.cli</string>
    <string>start</string>
    <string>--host</string><string>{host}</string>
    <string>--port</string><string>{port}</string>
  </array>
  <key>WorkingDirectory</key><string>{cwd}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
"""
        return BackgroundServiceManifest(
            node_id=node_id,
            platform_id=spec.platform_id,
            service_kind="launchd",
            service_name=label,
            default_install_path=plist_path,
            content=content,
            content_sha256=sha256_bytes(content.encode("utf-8")),
            install_command=["launchctl", "load", "-w", plist_path],
            uninstall_command=["launchctl", "unload", "-w", plist_path],
        )

    if kind == "systemd_user":
        unit = f"siri-node-{safe_id}.service"
        unit_path = f"~/.config/systemd/user/{unit}"
        content = f"""[Unit]
Description=SIRI Sovereign Background Node ({safe_id})
After=network-online.target

[Service]
Type=simple
WorkingDirectory={cwd}
ExecStart={py_exe} -m siri.cli start --host {host} --port {port}
Restart=always
RestartSec=5
Nice=10

[Install]
WantedBy=default.target
"""
        return BackgroundServiceManifest(
            node_id=node_id,
            platform_id=spec.platform_id,
            service_kind="systemd_user",
            service_name=unit,
            default_install_path=unit_path,
            content=content,
            content_sha256=sha256_bytes(content.encode("utf-8")),
            install_command=["systemctl", "--user", "enable", "--now", unit],
            uninstall_command=["systemctl", "--user", "disable", "--now", unit],
        )

    if kind == "windows_task":
        task_name = f"SIRI-Node-{safe_id}"
        xml_path = rf"%LOCALAPPDATA%\SIRI\{task_name}.xml"
        content = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>
  <Settings><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
  <RunOnlyIfIdle>false</RunOnlyIfIdle></Settings>
  <Actions Context="Author"><Exec>
    <Command>{py_exe}</Command>
    <Arguments>-m siri.cli start --host {host} --port {port}</Arguments>
    <WorkingDirectory>{cwd}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""
        return BackgroundServiceManifest(
            node_id=node_id,
            platform_id=spec.platform_id,
            service_kind="windows_task",
            service_name=task_name,
            default_install_path=xml_path,
            content=content,
            content_sha256=sha256_bytes(content.encode("utf-8")),
            install_command=["schtasks", "/Create", "/TN", task_name, "/XML", xml_path, "/F"],
            uninstall_command=["schtasks", "/Delete", "/TN", task_name, "/F"],
        )

    # Mobile PWA Service Worker
    return BackgroundServiceManifest(
        node_id=node_id,
        platform_id=spec.platform_id,
        service_kind="pwa_service_worker",
        service_name=f"siri-pwa-sw-{safe_id}",
        default_install_path="/sw.js",
        content=_PWA_SERVICE_WORKER_JS,
        content_sha256=sha256_bytes(_PWA_SERVICE_WORKER_JS.encode("utf-8")),
        install_command=["navigator.serviceWorker.register('/sw.js')"],
        uninstall_command=["registration.unregister()"],
    )


def validate_service_manifest(manifest: BackgroundServiceManifest) -> tuple[bool, str]:
    """Syntactically validate a generated native background daemon manifest."""
    if not manifest.content.strip():
        return False, "empty_manifest"
    if manifest.service_kind in {"launchd", "windows_task"}:
        try:
            ElementTree.fromstring(manifest.content)
        except ElementTree.ParseError as exc:
            return False, f"invalid_xml:{exc}"
        return True, f"valid_{manifest.service_kind}_xml"
    if manifest.service_kind == "systemd_user":
        ok = all(sec in manifest.content for sec in ("[Unit]", "[Service]", "[Install]"))
        return ok, "valid_systemd_unit" if ok else "missing_systemd_sections"
    ok = "self.addEventListener" in manifest.content
    return ok, "valid_pwa_service_worker" if ok else "invalid_service_worker"


def _probe_user_idle_seconds() -> float | None:
    """Read real OS user idle seconds (macOS IOHIDSystem / Linux xprintidle); None if unreadable."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        try:
            out = subprocess.check_output(
                ["ioreg", "-c", "IOHIDSystem"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            for line in out.splitlines():
                if "HIDIdleTime" in line and "=" in line:
                    raw = line.split("=")[-1].strip()
                    if raw.isdigit():
                        return int(raw) / 1_000_000_000.0
        except (subprocess.SubprocessError, FileNotFoundError, ValueError):
            return None
    if sys_name == "linux":
        try:
            out = subprocess.check_output(
                ["xprintidle"], text=True, stderr=subprocess.DEVNULL, timeout=2
            ).strip()
            if out.isdigit():
                return int(out) / 1000.0
        except (subprocess.SubprocessError, FileNotFoundError, ValueError):
            return None
    return None


def _probe_ac_power() -> bool | None:
    """Read real AC power state across macOS and Linux; return None if unreadable."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        try:
            out = subprocess.check_output(
                ["pmset", "-g", "batt"], text=True, stderr=subprocess.DEVNULL, timeout=2
            )
            if "AC Power" in out:
                return True
            if "Battery Power" in out:
                return False
        except (subprocess.SubprocessError, FileNotFoundError):
            return None
    if sys_name == "linux":
        try:
            ps_root = Path("/sys/class/power_supply")
            if ps_root.exists():
                for entry in ps_root.iterdir():
                    online = entry / "online"
                    ptype = entry / "type"
                    if (
                        online.exists()
                        and ptype.exists()
                        and ptype.read_text(encoding="utf-8").strip().lower() == "mains"
                    ):
                        return online.read_text(encoding="utf-8").strip() == "1"
        except OSError:
            return None
    return None


def _probe_network_up() -> bool | None:
    """Check whether a non-loopback network interface is active; None if unreadable."""
    sys_name = platform.system().lower()
    if sys_name == "linux":
        try:
            net_root = Path("/sys/class/net")
            if net_root.exists():
                for iface in net_root.iterdir():
                    if iface.name == "lo":
                        continue
                    state_f = iface / "operstate"
                    if state_f.exists() and state_f.read_text(encoding="utf-8").strip() == "up":
                        return True
                return False
        except OSError:
            return None
    if sys_name == "darwin":
        try:
            out = subprocess.check_output(
                ["ifconfig"], text=True, stderr=subprocess.DEVNULL, timeout=2
            )
            return "status: active" in out
        except (subprocess.SubprocessError, FileNotFoundError):
            return None
    return None


def probe_live_host_conditions(min_idle_seconds: float = 300.0) -> DeviceConditionSnapshot:
    """Measure real host AC power, network, idle, and available RAM; fail-safe unavailable."""
    hw = collect_hardware_profile()
    # Use REAL available RAM (never total installed RAM!); 0.0 if unreadable (fail-safe)
    avail_ram_gb = float(hw.get("available_memory_gb") or 0.0)
    idle_s = _probe_user_idle_seconds()
    ac_power = _probe_ac_power()
    net_up = _probe_network_up()
    return DeviceConditionSnapshot(
        is_idle=(idle_s is not None and idle_s >= min_idle_seconds),
        is_plugged_in=(ac_power is True),
        is_on_wifi=(net_up is True),
        available_ram_gb=avail_ram_gb,
    )


class BackgroundConditionMonitor:
    """Async background loop continuously enforcing user idle/power/Wi-Fi opt-in conditions."""

    def __init__(
        self,
        *,
        poll_interval_s: float = 15.0,
        condition_probe: Callable[[], DeviceConditionSnapshot] = probe_live_host_conditions,
        on_tick: Callable[[DeviceConditionSnapshot], int] | None = None,
    ) -> None:
        self.poll_interval_s = poll_interval_s
        self.condition_probe = condition_probe
        self.on_tick = on_tick
        self.tick_count = 0
        self.last_snapshot: DeviceConditionSnapshot | None = None
        self.running = False
        self._task: asyncio.Task[None] | None = None

    def run_once(self) -> DeviceConditionSnapshot:
        """Execute one deterministic condition-check tick."""
        snap = self.condition_probe()
        self.last_snapshot = snap
        self.tick_count += 1
        if self.on_tick is not None:
            self.on_tick(snap)
        return snap

    async def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while self.running:
            self.run_once()
            await asyncio.sleep(self.poll_interval_s)

    async def stop(self) -> None:
        self.running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
