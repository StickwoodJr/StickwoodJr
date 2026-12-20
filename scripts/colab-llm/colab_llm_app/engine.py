"""High-efficiency Colab runtime manager, parallel bootstrap, and telemetry backend."""

from __future__ import annotations

import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .models import GPU_SPECS, MODELS, RuntimePlan, resolve_runtime_plan

COLAB_BIN = shutil.which("colab") or str(pathlib.Path.home() / ".local/bin/colab")
COLAB_PY = str(pathlib.Path.home() / ".local/share/colab-cli-venv/bin/python")
SSH_KEY = str(pathlib.Path.home() / ".ssh/id_ed25519")
STATE_DIR = pathlib.Path.home() / ".config/colab-llm"
STATE_FILE = STATE_DIR / "state.json"
SETTINGS_FILE = STATE_DIR / "settings.json"
TUNNEL_LOG = STATE_DIR / "ssh-tunnel.log"
OPENCODE_CFG = pathlib.Path.home() / ".config/opencode/opencode.json"
SESSION_NAME = "llm"

DEFAULT_SETTINGS: dict = {
    "theme": "graphite",
    "idle_minutes": 30,
    "auto_open_opencode": True,
    "chat_temp": 0.7,
    "show_thinking": True,
    "system_prompt": "",
}


@dataclass
class UsageInfo:
    balance: float | None = None
    rate_per_hr: float | None = None
    active_assignments: int = 0
    raw: str = ""
    fetched_at: float = 0.0

    def est_hours_left(self, fallback_rate: float = 0.0) -> float | None:
        if self.balance is None:
            return None
        rate = self.rate_per_hr if (self.rate_per_hr and self.rate_per_hr > 0) else fallback_rate
        if rate <= 0:
            return None
        return self.balance / rate


# ---------------------------------------------------------------------------
# Local State, Settings & Utilities
# ---------------------------------------------------------------------------


def load_settings() -> dict:
    merged = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            merged.update(json.loads(SETTINGS_FILE.read_text()))
        except Exception:
            pass
    return merged


def save_settings(settings: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2) + "\n")


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            return {}
    return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def clear_state() -> None:
    try:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
    except OSError:
        pass


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def ensure_colab_cli() -> None:
    if not pathlib.Path(COLAB_BIN).exists():
        sys.exit("ERROR: google-colab-cli (`colab`) not found. Reinstall google-colab-cli first.")


def is_colab_authenticated() -> bool:
    if not pathlib.Path(COLAB_PY).exists():
        return True
    check_code = (
        "import os, sys\n"
        "from colab_cli import auth\n"
        "ok = os.path.exists(auth.LEGACY_TOKEN_PATH)\n"
        "if not ok:\n"
        "    try:\n"
        "        ok = bool(auth._get_token_from_keyring())\n"
        "    except Exception:\n"
        "        ok = False\n"
        "sys.exit(0 if ok else 1)\n"
    )
    res = subprocess.run([COLAB_PY, "-c", check_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode == 0


def ensure_authenticated() -> None:
    if is_colab_authenticated():
        return
    print("First-time setup: sign into your Google AI Pro account (saved in OS keyring).", flush=True)
    res = subprocess.run([COLAB_BIN, "usage"])
    if res.returncode != 0:
        sys.exit("ERROR: Google Colab authentication failed.")


def ensure_ssh_key() -> str:
    key = pathlib.Path(SSH_KEY)
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    return str(key)


def copy_to_system_clipboard(text: str) -> bool:
    """Copy text to Linux clipboard using wl-copy, xclip, or xsel."""
    for cmd in (
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text, text=True, check=True, timeout=2)
                return True
            except Exception:
                continue
    return False


def open_browser_url(url: str) -> bool:
    for opener in ("xdg-open", "sensible-browser", "google-chrome", "firefox"):
        if shutil.which(opener):
            try:
                env = os.environ.copy()
                env.setdefault("DISPLAY", ":0")
                subprocess.Popen(
                    [opener, url],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except Exception:
                continue
    return False


def update_opencode_config(port: int, api_key: str, plan: RuntimePlan) -> bool:
    if not OPENCODE_CFG.exists():
        return False
    try:
        data = json.loads(OPENCODE_CFG.read_text())
        prov = data.setdefault("provider", {}).setdefault(
            "colab-g4",
            {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Colab GPU (Abliterated)",
                "options": {},
                "models": {},
            },
        )
        prov["name"] = "Colab GPU (Abliterated)"
        prov.setdefault("options", {})["baseURL"] = f"http://127.0.0.1:{port}/v1"
        prov["options"]["apiKey"] = api_key
        prov.setdefault("models", {})[plan.alias] = {
            "name": f"{plan.display_name} ({plan.ctx_size // 1024}K)",
            "tool_call": True,
            "reasoning": True,
            "limit": {
                "context": plan.ctx_size,
                "output": plan.output_tokens,
            },
        }
        OPENCODE_CFG.write_text(json.dumps(data, indent=2) + "\n")
        return True
    except Exception:
        return False


def launch_opencode_desktop() -> bool:
    if not shutil.which("OpenCode"):
        return False
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"
    env["WEBKIT_DISABLE_COMPOSITING_MODE"] = "1"
    try:
        subprocess.Popen(
            ["OpenCode"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


def fetch_colab_usage() -> UsageInfo:
    """Query `colab usage` and parse Compute Unit balance, burn rate, and active assignments."""
    try:
        res = subprocess.run([COLAB_BIN, "usage"], capture_output=True, text=True, timeout=15)
        raw = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
        info = UsageInfo(raw=raw, fetched_at=time.time())
        m_bal = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)", raw, re.I)
        if m_bal:
            info.balance = float(m_bal.group(1))
        m_rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)", raw, re.I)
        if m_rate:
            info.rate_per_hr = float(m_rate.group(1))
        m_act = re.search(r"Active assignments:\s*([0-9]+)", raw, re.I)
        if m_act:
            info.active_assignments = int(m_act.group(1))
        return info
    except Exception as e:
        return UsageInfo(raw=str(e), fetched_at=time.time())


# ---------------------------------------------------------------------------
# SSH Tunnel Management & Instant Reconnect
# ---------------------------------------------------------------------------


def kill_existing_tunnel() -> None:
    state = load_state()
    pid = state.get("tunnel_pid")
    if pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.3)
            if pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    subprocess.run(
        ["pkill", "-f", f"colab ssh --proxy-mode -s {SESSION_NAME}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def start_ssh_tunnel(port: int, stats_port: int) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    key = ensure_ssh_key()
    proxy_cmd = f"{COLAB_BIN} ssh --proxy-mode -s {SESSION_NAME} --force"
    ssh_cmd = [
        "ssh",
        "-N",
        "-L", f"127.0.0.1:{port}:127.0.0.1:{port}",
        "-L", f"127.0.0.1:{stats_port}:127.0.0.1:{stats_port}",
        "-o", f"ProxyCommand={proxy_cmd}",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "TCPKeepAlive=yes",
        "-o", "Compression=no",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "LogLevel=ERROR",
        "-i", key,
        "root@colab-runtime",
    ]
    log_fp = open(TUNNEL_LOG, "w")
    proc = subprocess.Popen(
        ssh_cmd,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return proc.pid


def probe_local_server(port: int, api_key: str, timeout: float = 2.0) -> dict | None:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def wait_for_local_server(port: int, api_key: str, tunnel_pid: int, timeout_s: int = 45) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not pid_alive(tunnel_pid):
            err = TUNNEL_LOG.read_text() if TUNNEL_LOG.exists() else ""
            raise RuntimeError(f"SSH tunnel exited prematurely.\n{err}")
        data = probe_local_server(port, api_key, timeout=2.5)
        if data is not None:
            return data
        time.sleep(0.6)
    err = TUNNEL_LOG.read_text() if TUNNEL_LOG.exists() else ""
    raise RuntimeError(f"Timed out waiting for SSH tunnel on 127.0.0.1:{port}.\n{err}")


def try_reconnect_existing(
    *,
    requested_model: str,
    requested_gpu: str,
    port: int,
    fresh: bool = False,
) -> dict | None:
    """If a live Colab runtime + llama-server matching the request already exists, reconnect in ~2s."""
    if fresh:
        return None
    state = load_state()
    if not state or not state.get("api_key"):
        return None
    if state.get("model") != requested_model:
        return None
    if requested_gpu.lower() != "auto" and state.get("gpu_used", "").upper() != requested_gpu.upper():
        return None

    saved_port = int(state.get("port", port))
    if saved_port != port:
        return None
    stats_port = int(state.get("stats_port", port + 1))
    api_key = state["api_key"]

    # Case 1: Tunnel and server already live right now (< 100ms reconnect!)
    if pid_alive(state.get("tunnel_pid")):
        if probe_local_server(port, api_key, timeout=1.5) is not None:
            return state

    # Case 2: Tunnel died / closed, check if Colab session `llm` is still active
    st = subprocess.run([COLAB_BIN, "status", "-s", SESSION_NAME], capture_output=True, text=True)
    if st.returncode != 0:
        return None
    kill_existing_tunnel()
    tunnel_pid = start_ssh_tunnel(port, stats_port)
    try:
        wait_for_local_server(port, api_key, tunnel_pid, timeout_s=15)
        state["tunnel_pid"] = tunnel_pid
        save_state(state)
        return state
    except Exception:
        kill_existing_tunnel()
        return None


def teardown_all(on_step: Callable[[str], None] | None = None) -> UsageInfo:
    if on_step:
        on_step("Closing encrypted SSH tunnel...")
    kill_existing_tunnel()
    if on_step:
        on_step("Terminating active Google Colab sessions...")
    subprocess.run([COLAB_BIN, "stop", "--all"], capture_output=True, text=True)
    clear_state()
    if on_step:
        on_step("Verifying 0 active assignments...")
    return fetch_colab_usage()


# ---------------------------------------------------------------------------
# GPU Provisioning
# ---------------------------------------------------------------------------


def provision_gpu(
    gpu_pref: str,
    *,
    allow_l4_fallback: bool = True,
    allow_t4_fallback: bool = False,
    on_event: Callable[[dict], None] | None = None,
) -> tuple[str, str]:
    """Stop any stale `llm` session and provision the best available GPU."""
    def emit(ev: dict) -> None:
        if on_event:
            on_event(ev)

    subprocess.run([COLAB_BIN, "stop", "-s", SESSION_NAME], capture_output=True, text=True)

    pref = gpu_pref.lower()
    if pref == "auto":
        attempts: list[tuple[str, bool, int]] = [
            ("G4", False, 0),
            ("A100", True, 0),
            ("A100", False, 0),
        ]
        if allow_l4_fallback:
            attempts.append(("L4", False, 1))
        if allow_t4_fallback:
            attempts.append(("T4", True, 0))
            attempts.append(("T4", False, 0))
    else:
        g = gpu_pref.upper()
        if g == "A100":
            attempts = [("A100", True, 0), ("A100", False, 1)]
        elif g == "T4":
            attempts = [("T4", True, 0), ("T4", False, 1)]
        else:
            attempts = [(g, False, 1)]

    last_err = ""
    total = len(attempts)
    for idx, (gpu, high_mem, retries) in enumerate(attempts, start=1):
        shape_lbl = " High-RAM" if high_mem else ""
        emit({
            "stage": "provision",
            "status": "running",
            "gpu": f"{gpu}{shape_lbl}",
            "attempt": idx,
            "total": total,
            "msg": f"Requesting {gpu}{shape_lbl} ({idx}/{total})...",
        })
        cmd = [COLAB_BIN, "new", "-s", SESSION_NAME, "--gpu", gpu]
        if high_mem:
            cmd.append("--high-mem")
        env = os.environ.copy()
        env["COLAB_CLI_ASSIGN_RETRIES"] = str(retries)
        env["COLAB_CLI_RETRY_BACKOFF"] = "3"
        res = subprocess.run(cmd, capture_output=True, text=True, env=env)
        out = (res.stdout or "") + "\n" + (res.stderr or "")
        if res.returncode == 0:
            st = subprocess.run([COLAB_BIN, "status", "-s", SESSION_NAME], capture_output=True, text=True)
            st_txt = ((st.stdout or "") + "\n" + (st.stderr or "")).strip()
            actual_gpu = gpu
            m = re.search(r"Hardware:\s*(\S+)", st_txt)
            if m:
                actual_gpu = m.group(1).upper()
            emit({
                "stage": "provision",
                "status": "done",
                "gpu": actual_gpu,
                "shape": shape_lbl.strip(),
                "msg": f"Allocated {actual_gpu}{shape_lbl}",
            })
            return actual_gpu, st_txt

        last_err = out.strip()
        short_err = (
            "pool saturated (503)"
            if "503" in last_err
            else (last_err.splitlines()[-1] if last_err else "unavailable")
        )
        emit({
            "stage": "provision",
            "status": "retry",
            "gpu": f"{gpu}{shape_lbl}",
            "msg": f"{gpu}{shape_lbl} unavailable: {short_err}",
        })
        subprocess.run([COLAB_BIN, "stop", "-s", SESSION_NAME], capture_output=True, text=True)

    raise RuntimeError(f"Could not provision Colab GPU ({gpu_pref}).\n{last_err}")


# ---------------------------------------------------------------------------
# Ultra-Low-Overhead Continuous Remote Telemetry & Log Daemon
# ---------------------------------------------------------------------------

REMOTE_STATS_SERVER_CODE = textwrap.dedent(
    """\
    import http.server, json, os, shutil, subprocess, sys, threading, time, urllib.parse

    PORT = int(sys.argv[1])
    LOG_PATH = "/content/llama_server.log"

    _lock = threading.Lock()
    _gpu_state = {
        "name": "Initializing...",
        "util_pct": 0.0,
        "vram_used_gb": 0.0,
        "vram_total_gb": 0.0,
        "temp_c": 0.0,
        "power_w": None,
        "clock_sm_mhz": None,
        "clock_mem_mhz": None,
    }
    _cached_json = b"{}"
    _prev_cpu = None


    def _safe_float(val, default=0.0):
        v = (val or "").strip()
        if not v or v in ("N/A", "[N/A]", "[Not Supported]"):
            return default
        try:
            return float(v)
        except ValueError:
            return default


    def _gpu_reader_loop():
        # Single continuous nvidia-smi stream -> zero process spawning per poll (~95% less CPU!)
        cmd = [
            "nvidia-smi",
            "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.sm,clocks.mem",
            "--format=csv,noheader,nounits",
            "-lms",
            "1000",
        ]
        while True:
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
                assert proc.stdout is not None
                for line in proc.stdout:
                    parts = [p.strip() for p in line.strip().split(",")]
                    if len(parts) < 5:
                        continue
                    data = {
                        "name": parts[0],
                        "util_pct": _safe_float(parts[1], 0.0),
                        "vram_used_gb": round(_safe_float(parts[2], 0.0) / 1024.0, 2),
                        "vram_total_gb": round(_safe_float(parts[3], 0.0) / 1024.0, 2),
                        "temp_c": _safe_float(parts[4], 0.0),
                        "power_w": _safe_float(parts[5], None) if len(parts) > 5 else None,
                        "clock_sm_mhz": _safe_float(parts[6], None) if len(parts) > 6 else None,
                        "clock_mem_mhz": _safe_float(parts[7], None) if len(parts) > 7 else None,
                    }
                    with _lock:
                        _gpu_state.update(data)
                proc.wait()
            except Exception:
                pass
            time.sleep(2.0)


    def _read_cpu_pct():
        global _prev_cpu
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        if _prev_cpu is None:
            _prev_cpu = (idle, total)
            return 0.0
        di = idle - _prev_cpu[0]
        dt = total - _prev_cpu[1]
        _prev_cpu = (idle, total)
        if dt <= 0:
            return 0.0
        return round(100.0 * (1.0 - di / dt), 1)


    def _read_mem():
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0])
        total_gb = info.get("MemTotal", 0) / (1024 * 1024)
        avail_gb = info.get("MemAvailable", 0) / (1024 * 1024)
        return round(total_gb - avail_gb, 2), round(total_gb, 2)


    def _host_sampler_loop():
        global _cached_json
        _read_cpu_pct()
        cores = os.cpu_count() or 1
        while True:
            try:
                ram_used, ram_total = _read_mem()
                disk = shutil.disk_usage("/content")
                cpu_pct = _read_cpu_pct()
                with _lock:
                    gpu_copy = dict(_gpu_state)
                payload = {
                    "gpu": gpu_copy,
                    "cpu_pct": cpu_pct,
                    "cpu_cores": cores,
                    "ram_used_gb": ram_used,
                    "ram_total_gb": ram_total,
                    "disk_used_gb": round(disk.used / 1e9, 1),
                    "disk_total_gb": round(disk.total / 1e9, 1),
                    "ts": time.time(),
                }
                raw = json.dumps(payload).encode()
                with _lock:
                    _cached_json = raw
            except Exception:
                pass
            time.sleep(1.0)


    def _tail_logs(max_lines: int) -> bytes:
        try:
            if not os.path.exists(LOG_PATH):
                return b""
            with open(LOG_PATH, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                read_sz = min(size, 131072)
                f.seek(size - read_sz)
                chunk = f.read().decode("utf-8", errors="replace")
            lines = chunk.splitlines()[-max_lines:]
            return ("\\n".join(lines) + ("\\n" if lines else "")).encode("utf-8")
        except Exception as e:
            return f"error reading logs: {e}\\n".encode("utf-8")


    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/logs":
                qs = urllib.parse.parse_qs(parsed.query)
                n = min(1000, max(10, int(qs.get("n", ["200"])[0])))
                body = _tail_logs(n)
                ctype = "text/plain; charset=utf-8"
            else:
                with _lock:
                    body = _cached_json
                ctype = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass


    threading.Thread(target=_gpu_reader_loop, daemon=True).start()
    threading.Thread(target=_host_sampler_loop, daemon=True).start()
    time.sleep(0.25)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    """
)


# ---------------------------------------------------------------------------
# Parallel Remote Bootstrap Script Generator
# ---------------------------------------------------------------------------


def build_remote_bootstrap(
    plan: RuntimePlan,
    *,
    port: int,
    stats_port: int,
    api_key: str,
    is_hotswap: bool = False,
) -> str:
    """Build remote Colab Python bootstrap with parallel downloads, smart tuning, and @@EVT output."""
    return textwrap.dedent(
        f"""\
        import concurrent.futures, json, os, pathlib, shutil, subprocess, sys, threading, time, urllib.request

        REPO = {plan.repo!r}
        QUANT = {plan.quant!r}
        ALIAS = {plan.alias!r}
        CTX_SIZE = {plan.ctx_size!r}
        PORT = {port!r}
        STATS_PORT = {stats_port!r}
        API_KEY = {api_key!r}
        TEMP = {plan.temp!r}
        TOP_P = {plan.top_p!r}
        EXPECTED_GB = {plan.expected_gb!r}
        KV_TYPE = {plan.kv_cache_type!r}
        FIT_TARGET = {plan.fit_target_mb!r}
        BATCH_SIZE = {plan.batch_size!r}
        UBATCH_SIZE = {plan.ubatch_size!r}
        IS_HOTSWAP = {is_hotswap!r}

        _emit_lock = threading.Lock()

        def emit(stage, **kw):
            payload = {{"stage": stage, **kw}}
            with _emit_lock:
                print("@@EVT " + json.dumps(payload), flush=True)

        # 1. Hardware summary
        gpu_info = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            text=True,
        ).strip()
        mem_gb = 0.0
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal:"):
                mem_gb = int(line.split()[1]) / (1024 * 1024)
                break
        disk = shutil.disk_usage("/content")
        emit(
            "hardware",
            gpu_info=gpu_info,
            ram_gb=round(mem_gb, 1),
            disk_free_gb=round(disk.free / 1e9, 1),
            msg=f"{{gpu_info}} | {{mem_gb:.1f}} GB RAM | {{disk.free/1e9:.1f}} GB free",
        )

        # If hot-swapping, stop old llama-server immediately to free VRAM & CPU before downloading
        if IS_HOTSWAP:
            subprocess.run(["pkill", "-f", "llama-server"], check=False)
            time.sleep(0.5)

        LLAMA_DIR = pathlib.Path("/content/llama-bin")
        LLAMA_DIR.mkdir(parents=True, exist_ok=True)
        MODEL_DIR = pathlib.Path("/content/models") / ALIAS
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        pattern = QUANT if QUANT.endswith(".gguf") else f"{{QUANT}}/*.gguf"

        def task_install_llama():
            found = list(LLAMA_DIR.rglob("llama-server"))
            if found:
                emit("engine", status="done", tag="cached", msg="llama.cpp already present (cached)")
                return found[0]
            emit("engine", status="running", msg="Resolving latest CUDA 12.8 llama.cpp release...")
            fallback_tag = "b13530"
            llama_url = f"https://github.com/ggml-org/llama.cpp/releases/download/{{fallback_tag}}/llama-{{fallback_tag}}-bin-ubuntu-cuda-12.8-x64.tar.gz"
            cudart_url = f"https://github.com/ggml-org/llama.cpp/releases/download/{{fallback_tag}}/cudart-llama-{{fallback_tag}}-bin-ubuntu-cuda-12.8-x64.tar.gz"
            selected_tag = fallback_tag
            try:
                req = urllib.request.Request(
                    "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10",
                    headers={{"User-Agent": "colab-llm-cli"}},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    releases = json.loads(resp.read().decode())
                for rel in releases:
                    assets = {{a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}}
                    l_m = [u for n, u in assets.items() if n.startswith("llama-") and "ubuntu-cuda-12.8-x64.tar.gz" in n]
                    c_m = [u for n, u in assets.items() if n.startswith("cudart-llama-") and "ubuntu-cuda-12.8-x64.tar.gz" in n]
                    if l_m and c_m:
                        llama_url, cudart_url = l_m[0], c_m[0]
                        selected_tag = rel.get("tag_name", fallback_tag)
                        break
            except Exception:
                pass

            emit("engine", status="running", tag=selected_tag, msg=f"Downloading llama.cpp {{selected_tag}} + CUDA runtime in parallel...")

            def _fetch_file(pair):
                url, dst = pair
                subprocess.run(["curl", "-fsSL", url, "-o", dst], check=True)
                return dst

            tars = [(llama_url, "/tmp/llama_bin.tar.gz"), (cudart_url, "/tmp/cudart_bin.tar.gz")]
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                downloaded = list(pool.map(_fetch_file, tars))
            for dst in downloaded:
                subprocess.run(["tar", "-xzf", dst, "-C", str(LLAMA_DIR)], check=True)
                try:
                    os.unlink(dst)
                except OSError:
                    pass

            found = list(LLAMA_DIR.rglob("llama-server"))
            assert found, "llama-server not found after extraction"
            emit("engine", status="done", tag=selected_tag, msg=f"llama.cpp {{selected_tag}} ready")
            return found[0]

        def task_download_model():
            # Skip slow pip install if huggingface_hub >= 0.25 is already present
            need_pip = True
            try:
                import huggingface_hub
                ver_parts = [int(x) for x in huggingface_hub.__version__.split(".")[:2]]
                if ver_parts >= [0, 25]:
                    need_pip = False
            except Exception:
                need_pip = True
            if need_pip:
                emit("model_dl", status="running", pct=0.0, gb=0.0, expected_gb=EXPECTED_GB, mbs=0.0, msg="Updating huggingface_hub...")
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "huggingface_hub"], check=True)

            os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
            os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
            from huggingface_hub import snapshot_download

            emit("model_dl", status="running", pct=0.0, gb=0.0, expected_gb=EXPECTED_GB, mbs=0.0, msg=f"Downloading {{REPO}} ({{pattern}})...")

            stop_mon = threading.Event()
            t0 = time.time()

            def dir_bytes(root):
                total = 0
                for dp, _, fns in os.walk(root):
                    for fn in fns:
                        try:
                            total += os.path.getsize(os.path.join(dp, fn))
                        except OSError:
                            pass
                return total

            def mon():
                prev_b = dir_bytes(MODEL_DIR)
                prev_t = time.time()
                while not stop_mon.wait(1.2):
                    cur_b = dir_bytes(MODEL_DIR)
                    cur_t = time.time()
                    dt = max(0.1, cur_t - prev_t)
                    mbs = max(0.0, (cur_b - prev_b) / dt / 1e6)
                    gb = cur_b / 1e9
                    pct = min(99.0, (gb / EXPECTED_GB * 100.0)) if EXPECTED_GB > 0 else 0.0
                    eta_s = None
                    if EXPECTED_GB > 0 and mbs > 5.0 and gb < EXPECTED_GB:
                        eta_s = int(((EXPECTED_GB - gb) * 1000.0) / mbs)
                    emit(
                        "model_dl",
                        status="running",
                        gb=round(gb, 2),
                        expected_gb=EXPECTED_GB,
                        pct=round(pct, 1),
                        mbs=round(mbs, 0),
                        eta_s=eta_s,
                        msg=f"{{gb:.1f}} / ~{{EXPECTED_GB:.1f}} GB @ {{mbs:.0f}} MB/s",
                    )
                    prev_b, prev_t = cur_b, cur_t

            mt = threading.Thread(target=mon, daemon=True)
            mt.start()
            try:
                snapshot_download(
                    repo_id=REPO,
                    local_dir=str(MODEL_DIR),
                    allow_patterns=[pattern],
                    token=False,
                )
            finally:
                stop_mon.set()
                mt.join(timeout=2.0)

            elapsed = time.time() - t0
            final_gb = dir_bytes(MODEL_DIR) / 1e9
            avg_mbs = (final_gb * 1000.0) / max(0.1, elapsed)
            emit(
                "model_dl",
                status="done",
                gb=round(final_gb, 2),
                expected_gb=round(final_gb, 2),
                pct=100.0,
                mbs=round(avg_mbs, 0),
                elapsed_s=round(elapsed, 1),
                msg=f"{{final_gb:.1f}} GB in {{elapsed:.1f}}s (avg {{avg_mbs:.0f}} MB/s)",
            )

            if QUANT.endswith(".gguf"):
                mp = MODEL_DIR / QUANT
                assert mp.exists(), f"Downloaded file not found: {{mp}}"
                return str(mp)
            shards = sorted((MODEL_DIR / QUANT).glob("*-00001-of-*.gguf"))
            if not shards:
                shards = sorted((MODEL_DIR / QUANT).glob("*.gguf"))
            assert shards, f"No GGUF files found in {{MODEL_DIR / QUANT}}"
            return str(shards[0])

        # Start telemetry sidecar early if not already running so hardware is live immediately
        stats_script = pathlib.Path("/content/colab_stats_server.py")
        stats_script.write_text({REMOTE_STATS_SERVER_CODE!r})
        if not IS_HOTSWAP:
            subprocess.run(["pkill", "-f", "colab_stats_server.py"], check=False)
            subprocess.Popen(
                [sys.executable, str(stats_script), str(STATS_PORT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )

        # Run llama.cpp installation AND model download concurrently!
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_llama = pool.submit(task_install_llama)
            f_model = pool.submit(task_download_model)
            LLAMA_SERVER = f_llama.result()
            MODEL_PATH = f_model.result()

        os.chmod(LLAMA_SERVER, 0o755)
        LLAMA_LIB_DIR = ":".join(sorted({{str(x) for x in [LLAMA_DIR, *LLAMA_DIR.rglob("*")] if x.is_dir()}}))

        # Stop any prior llama-server
        subprocess.run(["pkill", "-f", "llama-server"], check=False)
        time.sleep(0.5)

        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = f"{{LLAMA_LIB_DIR}}:{{env.get('LD_LIBRARY_PATH', '')}}"
        env["NVIDIA_TF32_OVERRIDE"] = "0"

        # Detect supported flags cleanly
        help_txt = ""
        try:
            help_txt = subprocess.check_output([str(LLAMA_SERVER), "--help"], env=env, stderr=subprocess.STDOUT, text=True, timeout=10)
        except Exception:
            pass

        threads = max(6, min(16, (os.cpu_count() or 12) // 2))
        cmd = [
            str(LLAMA_SERVER),
            "-m", MODEL_PATH,
            "--alias", ALIAS,
            "--host", "127.0.0.1",
            "--port", str(PORT),
            "--api-key", API_KEY,
            "--ctx-size", str(CTX_SIZE),
            "-np", "1",
            "-b", str(BATCH_SIZE),
            "-ub", str(UBATCH_SIZE),
            "--jinja",
            "--metrics",
            "-ctk", KV_TYPE,
            "-ctv", KV_TYPE,
            "--temp", TEMP,
            "--top-p", TOP_P,
            "-t", str(threads),
        ]
        if "--no-mmap" in help_txt:
            cmd.append("--no-mmap")
        if "--flash-attn" in help_txt:
            cmd.extend(["--flash-attn", "on"])
        if "--fit" in help_txt:
            cmd.extend(["--fit", "on", "--fit-target", str(FIT_TARGET)])

        LOG_FILE = "/content/llama_server.log"
        emit("vram_load", status="running", elapsed_s=0, msg=f"Loading {{ALIAS}} into VRAM (ctx={{CTX_SIZE}}, kv={{KV_TYPE}})...")
        log_fp = open(LOG_FILE, "w")
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )

        t_load = time.time()
        ready = False
        for i in range(240):
            if proc.poll() is not None:
                log_fp.flush()
                tail = "\\n".join(open(LOG_FILE).read().splitlines()[-40:])
                emit("error", msg="llama-server exited early", log=tail)
                sys.exit(1)
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{{PORT}}/health",
                    headers={{"Authorization": f"Bearer {{API_KEY}}"}},
                )
                with urllib.request.urlopen(req, timeout=2) as r:
                    if json.loads(r.read().decode()).get("status") == "ok":
                        ready = True
                        break
            except Exception:
                pass
            if i % 2 == 0:
                try:
                    v = subprocess.check_output(
                        ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                        text=True,
                        timeout=2,
                    ).strip().splitlines()[0]
                    u_mb, t_mb = [float(x.strip()) for x in v.split(",")]
                    emit(
                        "vram_load",
                        status="running",
                        vram_used_gb=round(u_mb / 1024.0, 2),
                        vram_total_gb=round(t_mb / 1024.0, 2),
                        pct=round((u_mb / max(1.0, t_mb)) * 100.0, 1),
                        elapsed_s=int(time.time() - t_load),
                        msg=f"VRAM {{u_mb/1024:.1f}} / {{t_mb/1024:.1f}} GB ({{int(time.time()-t_load)}}s)",
                    )
                except Exception:
                    pass
            time.sleep(1.0)

        if not ready:
            emit("error", msg="Timed out waiting for llama-server /health")
            sys.exit(1)

        load_s = round(time.time() - t_load, 1)
        vram = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"],
            text=True,
        ).strip()
        emit("vram_load", status="done", pct=100.0, elapsed_s=load_s, msg=f"Ready in {{load_s}}s ({{vram}})")
        emit("ready", vram=vram, load_s=load_s)
        """
    )


def run_remote_bootstrap(
    plan: RuntimePlan,
    *,
    port: int,
    stats_port: int,
    api_key: str,
    is_hotswap: bool = False,
    on_event: Callable[[dict], None] | None = None,
    on_raw_line: Callable[[str], None] | None = None,
) -> None:
    """Execute the remote bootstrap script on Colab and stream @@EVT progress events."""
    script = build_remote_bootstrap(
        plan,
        port=port,
        stats_port=stats_port,
        api_key=api_key,
        is_hotswap=is_hotswap,
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(script)
        tmp_path = tf.name

    try:
        proc = subprocess.Popen(
            [COLAB_BIN, "exec", "-s", SESSION_NAME, "--timeout", "300", "-f", tmp_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        last_lines: list[str] = []
        error_detail = ""
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if line.startswith("@@EVT "):
                try:
                    ev = json.loads(line[6:])
                    if ev.get("stage") == "error":
                        error_detail = (ev.get("msg", "") + "\n" + ev.get("log", "")).strip()
                    if on_event:
                        on_event(ev)
                    continue
                except json.JSONDecodeError:
                    pass
            if line:
                last_lines.append(line)
                if len(last_lines) > 40:
                    last_lines.pop(0)
                if on_raw_line:
                    on_raw_line(line)

        rc = proc.wait()
        if rc != 0:
            detail = error_detail or "\n".join(last_lines[-20:])
            raise RuntimeError(f"Remote setup failed (exit {rc}).\n{detail}")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def parse_prometheus_metrics(txt: str) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for line in txt.splitlines():
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([a-zA-Z0-9_:]+)(?:\{[^}]*\})?\s+([-+0-9.eE]+)$", line.strip())
        if m:
            try:
                metrics[m.group(1)] = float(m.group(2))
            except ValueError:
                pass
    return metrics


def make_api_key() -> str:
    return "sk-colab-" + secrets.token_hex(16)
