"""Full-screen Textual Terminal UI for colab-llm (btop/nvtop/Posting-inspired)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import Hit, Hits, Provider
from textual.containers import Container, Grid, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    ContentSwitcher,
    DataTable,
    Input,
    Markdown,
    RichLog,
    Select,
    Static,
    Switch,
)

from . import __version__
from .engine import (
    OPENCODE_CFG,
    SESSION_NAME,
    TUNNEL_LOG,
    UsageInfo,
    copy_to_system_clipboard,
    fetch_colab_usage,
    kill_existing_tunnel,
    launch_opencode_desktop,
    load_settings,
    make_api_key,
    open_browser_url,
    parse_prometheus_metrics,
    pid_alive,
    provision_gpu,
    run_remote_bootstrap,
    save_settings,
    save_state,
    start_ssh_tunnel,
    teardown_all,
    try_reconnect_existing,
    update_opencode_config,
    wait_for_local_server,
)
from .models import (
    GPU_SPECS,
    MODELS,
    RuntimePlan,
    build_custom_preset,
    gpu_compatibility,
    resolve_runtime_plan,
    short_quant,
)
from .themes import THEME_NAMES, THEMES
from .widgets import (
    BrailleGraph,
    KeyFooter,
    PrecisionGauge,
    TabItem,
    TabStrip,
    TopStatusBar,
    fmt_duration,
    fmt_mmss,
)


@dataclass
class SessionReceipt:
    duration_s: float = 0.0
    gpu: str = "none"
    model: str = "none"
    quant: str = ""
    tokens_generated: int = 0
    prompt_tokens: int = 0
    peak_tps: float = 0.0
    start_balance: float | None = None
    end_balance: float | None = None
    active_assignments: int = 0
    stopped_vm: bool = False


class ShutdownModal(ModalScreen[None]):
    """Clean centered modal displayed while terminating tunnel and Colab VM."""

    DEFAULT_CSS = """
    ShutdownModal {
        align: center middle;
        background: rgba(8, 10, 14, 0.80);
    }
    #shutdown-box {
        width: 58;
        height: auto;
        background: $surface;
        border: round $warning;
        padding: 1 2;
    }
    #shutdown-title {
        text-style: bold;
        color: $foreground;
        margin-bottom: 1;
    }
    #shutdown-step {
        color: $secondary;
    }
    """

    def compose(self) -> ComposeResult:
        with Container(id="shutdown-box"):
            yield Static("Shutting down Colab runtime", id="shutdown-title")
            yield Static("◌ Preparing cleanup...", id="shutdown-step")

    def set_step(self, msg: str) -> None:
        self.query_one("#shutdown-step", Static).update(f"◌ {msg}")


class ColabCommandProvider(Provider):
    """Fuzzy-searchable Command Palette (Ctrl+P) for all colab-llm actions."""

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        app = self.app
        assert isinstance(app, ColabLLMApp)

        commands: list[tuple[str, str, Any]] = [
            ("View: Monitor", "Hardware & inference telemetry", lambda: app.switch_tab("monitor")),
            ("View: Chat", "Private zero-tool direct terminal chat", lambda: app.switch_tab("chat")),
            ("View: Models", "Browse presets & hot-swap on active GPU", lambda: app.switch_tab("models")),
            ("View: Logs", "Searchable llama-server & SSH logs", lambda: app.switch_tab("logs")),
            ("View: Config", "Preferences, themes, and Compute Units", lambda: app.switch_tab("config")),
            ("Action: Launch OpenCode Desktop", "Start OpenCode connected to local tunnel", app.action_open_opencode),
            ("Action: Open Browser Chat UI", "Open private zero-tool web UI in browser", app.action_open_browser),
            ("Action: Copy API Key", "Copy session API key to clipboard", app.action_copy_key),
            ("Action: Copy Endpoint URL", "Copy OpenAI-compatible baseURL to clipboard", app.action_copy_url),
            ("Action: Reconnect SSH Tunnel", "Rebuild encrypted tunnel without restarting VM", app.action_reconnect_tunnel),
            ("Action: Toggle Idle Auto-Shutdown", "Pause or resume automatic idle teardown", app.action_toggle_idle_pause),
            ("Action: Refresh Compute Units", "Query latest Google Colab CU balance", app.action_refresh_usage),
            ("Action: Clear Chat History", "Reset conversation in Quick Chat tab", app.action_clear_chat),
            ("Action: Quit & Terminate Colab VM", "Stop tunnel and terminate all Colab sessions", app._begin_shutdown),
        ]
        for tname in THEME_NAMES:
            commands.append((f"Theme: {tname}", f"Switch terminal color theme to {tname}", lambda n=tname: app.apply_theme(n)))

        for name, help_text, callback in commands:
            score = matcher.match(name)
            if score > 0:
                yield Hit(score, matcher.highlight(name), callback, help=help_text)


class ColabLLMApp(App[SessionReceipt]):
    """Full-screen colab-llm Terminal UI."""

    TITLE = "colab-llm"
    COMMANDS = App.COMMANDS | {ColabCommandProvider}

    BINDINGS = [
        Binding("1", "tab_1", "Monitor", show=False),
        Binding("2", "tab_2", "Chat", show=False),
        Binding("3", "tab_3", "Models", show=False),
        Binding("4", "tab_4", "Logs", show=False),
        Binding("5", "tab_5", "Config", show=False),
        Binding("o", "open_opencode", "OpenCode", show=False),
        Binding("b", "open_browser", "Browser", show=False),
        Binding("c", "copy_key", "Copy Key", show=False),
        Binding("u", "copy_url", "Copy URL", show=False),
        Binding("r", "reconnect_tunnel", "Reconnect", show=False),
        Binding("p", "toggle_idle_pause", "Idle Guard", show=False),
        Binding("d", "toggle_boot_details", "Boot Logs", show=False),
        Binding("escape", "handle_escape", "Cancel", show=False),
        Binding("q", "quit_key", "Quit", show=False),
        Binding("ctrl+c", "force_quit", "Quit", show=False, priority=True),
        Binding("ctrl+q", "force_quit", "Quit", show=False, priority=True),
    ]

    CSS = """
    Screen {
        background: $background;
        color: $foreground;
        layout: vertical;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 0;
    }

    * {
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 0;
    }

    #idle-banner {
        height: 1;
        width: 100%;
        background: #3d1c1e;
        color: #ffaba8;
        padding: 0 2;
        display: none;
    }
    #idle-banner.-visible {
        display: block;
    }

    #main-switcher {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
    }

    /* Cards with btop / lazygit embedded hairline border titles */
    .card {
        background: $surface;
        border: round $border;
        border-title-color: $secondary;
        border-title-style: bold;
        border-title-align: left;
        border-subtitle-color: $secondary;
        border-subtitle-align: right;
        padding: 0 1;
    }
    .card:focus-within {
        border: round $primary;
        border-title-color: $primary;
    }

    /* Flat tactile engineer buttons (no chunky 3-row bevels) */
    .act-btn {
        height: 1;
        min-width: 10;
        border: none;
        background: $panel;
        color: $foreground;
        padding: 0 1;
        margin: 0 1 0 0;
    }
    .act-btn:hover {
        background: $primary;
        color: $background;
        text-style: bold;
    }
    .act-btn.-danger {
        color: $error;
    }
    .act-btn.-danger:hover {
        background: $error;
        color: $background;
    }
    .act-btn.-accent {
        color: $primary;
    }

    /* --- BOOT VIEW --- */
    #view-boot {
        align: center middle;
        padding: 1 2;
    }
    #boot-card {
        width: 96;
        max-width: 100%;
        height: auto;
        max-height: 100%;
        padding: 1 2;
    }
    #boot-header {
        margin-bottom: 1;
    }
    .boot-stage {
        height: 1;
        margin-bottom: 0;
    }
    .boot-gauge {
        margin: 0 0 1 2;
    }
    #boot-hw-line {
        color: $secondary;
        margin-top: 1;
        margin-bottom: 1;
    }
    #boot-raw-log {
        height: 8;
        background: $background;
        border: round $border;
        padding: 0 1;
        display: none;
    }
    #boot-raw-log.-visible {
        display: block;
    }

    /* --- MONITOR VIEW (2x2 Grid) --- */
    #monitor-grid {
        grid-size: 2 2;
        grid-columns: 1fr 1fr;
        grid-rows: 1fr 11;
        grid-gutter: 0 1;
        width: 1fr;
        height: 1fr;
        padding-top: 1;
    }
    #inf-hero {
        height: 2;
        margin-bottom: 1;
    }
    #graph-tps {
        height: 1fr;
        margin-bottom: 1;
    }
    #graph-gpu {
        height: 1fr;
        margin-bottom: 1;
    }
    #hw-gauges {
        height: auto;
    }
    #endpoint-info {
        height: 5;
        margin-bottom: 1;
    }
    .btn-row {
        height: 1;
        margin-bottom: 1;
    }
    #activity-log {
        height: 1fr;
        background: $surface;
        padding: 0;
    }

    /* --- CHAT VIEW --- */
    #view-chat {
        layout: vertical;
        padding-top: 1;
    }
    #chat-toolbar {
        height: 1;
        background: $surface;
        padding: 0 1;
        align: left middle;
        margin-bottom: 1;
    }
    #chat-mode-lbl {
        width: 1fr;
        color: $secondary;
    }
    #chat-scroll {
        height: 1fr;
        background: $surface;
        border: round $border;
        padding: 1 2;
        margin-bottom: 1;
    }
    .chat-msg {
        height: auto;
        margin-bottom: 1;
        padding: 0 1;
    }
    .chat-msg-user {
        border-left: thick $primary;
    }
    .chat-msg-ai {
        border-left: thick $success;
    }
    .chat-msg Markdown {
        margin: 0;
        padding: 0;
        background: transparent;
    }
    .chat-role {
        color: $secondary;
        height: 1;
        margin-bottom: 0;
    }
    .chat-think {
        color: $secondary;
        background: $background;
        padding: 0 1;
        margin: 0 0 1 0;
        border-left: solid $border;
    }
    .chat-meta {
        color: $secondary;
        height: 1;
        margin-top: 0;
    }
    #chat-input-row {
        height: 3;
        align: left middle;
    }
    #chat-input {
        width: 1fr;
        margin-right: 1;
    }
    #chat-send-btn {
        height: 3;
        min-width: 10;
    }

    /* --- MODELS VIEW --- */
    #view-models {
        layout: vertical;
        padding-top: 1;
    }
    #card-model-table {
        height: 1fr;
        margin-bottom: 1;
        padding: 0 1;
    }
    #models-table {
        height: 1fr;
        background: $surface;
    }
    #card-hotswap {
        height: auto;
        padding: 1 2;
    }
    #hotswap-custom-row {
        height: 3;
        margin-top: 1;
        align: left middle;
    }
    #custom-repo-in {
        width: 2fr;
        margin-right: 1;
    }
    #custom-quant-in {
        width: 1fr;
        margin-right: 1;
    }
    #hotswap-status {
        margin-top: 1;
        color: $secondary;
    }
    #hotswap-gauge {
        margin-top: 0;
        display: none;
    }
    #hotswap-gauge.-visible {
        display: block;
    }

    /* --- LOGS VIEW --- */
    #view-logs {
        layout: vertical;
        padding-top: 1;
    }
    #logs-toolbar {
        height: 3;
        align: left middle;
        margin-bottom: 1;
    }
    #log-filter-in {
        width: 1fr;
        margin-right: 1;
    }
    #card-logs {
        height: 1fr;
    }
    #engine-log-view {
        height: 1fr;
        background: $surface;
    }

    /* --- CONFIG VIEW --- */
    #config-grid {
        grid-size: 2 1;
        grid-columns: 1fr 1fr;
        grid-gutter: 0 1;
        width: 1fr;
        height: 1fr;
        padding-top: 1;
    }
    .cfg-row {
        height: 3;
        align: left middle;
        margin-bottom: 1;
    }
    .cfg-label {
        width: 24;
        color: $secondary;
    }
    .cfg-control {
        width: 1fr;
    }
    #cu-summary {
        height: auto;
        margin-bottom: 1;
    }
    """

    def __init__(
        self,
        *,
        model_key: str,
        gpu_pref: str,
        quant_override: str | None,
        ctx_override: int | None,
        port: int,
        no_open: bool,
        fresh: bool,
        idle_override: int | None,
        demo: bool = False,
    ) -> None:
        super().__init__()
        self.model_key = model_key
        self.gpu_pref = gpu_pref
        self.quant_override = quant_override
        self.ctx_override = ctx_override
        self.port = port
        self.stats_port = port + 1
        self.no_open = no_open
        self.fresh = fresh
        self.demo = demo

        self.settings = load_settings()
        if idle_override is not None:
            self.settings["idle_minutes"] = max(0, idle_override)

        self.api_key = make_api_key()
        self.gpu_used = "A100" if demo else ""
        self.plan: RuntimePlan = resolve_runtime_plan(
            model_key,
            self.gpu_used or "A100",
            quant_override=quant_override,
            ctx_override=ctx_override,
        )

        self.tunnel_pid: int | None = None
        self.allocated = False
        self.is_ready = False
        self.is_shutting_down = False
        self.is_hotswapping = False
        self.active_tab = "monitor"
        self.start_ts = time.time()
        self.last_activity_ts = time.time()
        self.idle_paused = False
        self.key_revealed = False

        # Telemetry state
        self.usage = UsageInfo(balance=376.57, rate_per_hr=9.6, active_assignments=1) if demo else UsageInfo()
        self.start_balance: float | None = self.usage.balance
        self.prev_gen_tok = 0.0
        self.prev_gen_sec = 0.0
        self.prev_prm_tok = 0.0
        self.prev_prm_sec = 0.0
        self.last_gen_tps = 0.0
        self.peak_gen_tps = 0.0
        self.last_prm_tps = 0.0
        self.last_ttft_s = 0.0
        self.total_gen_tok = 0
        self.total_prm_tok = 0
        self.req_active = 0
        self.kv_ratio = 0.0
        self.tunnel_latency_ms: float | None = None
        self.consecutive_misses = 0
        self.reconnecting = False

        # Chat state
        self.chat_history: list[dict[str, str]] = []
        self.chat_streaming = False
        self._chat_cancel = False
        self.chat_temp = float(self.settings.get("chat_temp", 0.7))
        self.show_thinking = bool(self.settings.get("show_thinking", True))

        # Logs state
        self.log_source = "llama"  # "llama" | "tunnel"
        self.log_follow = True
        self.log_filter = ""
        self._last_log_lines: list[str] = []

        # Async keep-alive HTTP client (single socket reuse!)
        self._http: httpx.AsyncClient | None = None
        self._receipt = SessionReceipt()

    # -----------------------------------------------------------------------
    # Lifecycle & Composition
    # -----------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield TopStatusBar(id="top-bar")
        yield TabStrip(id="tab-strip")
        yield Static("", id="idle-banner")

        with ContentSwitcher(initial="boot", id="main-switcher"):
            # --- BOOT VIEW ---
            with Container(id="boot"):
                with Vertical(id="boot-card", classes="card"):
                    yield Static("Initializing Colab GPU runtime", id="boot-header")
                    yield Static("  ○  1/5  Provision GPU          waiting...", id="st-provision", classes="boot-stage")
                    yield Static("  ○  2/5  Inference Engine       waiting...", id="st-engine", classes="boot-stage")
                    yield Static("  ○  3/5  Model Weights          waiting...", id="st-model", classes="boot-stage")
                    yield PrecisionGauge("Download", id="boot-dl-gauge", label_width=10, right_width=26)
                    yield Static("  ○  4/5  VRAM Load & Warmup     waiting...", id="st-vram", classes="boot-stage")
                    yield PrecisionGauge("VRAM", id="boot-vram-gauge", label_width=10, right_width=26)
                    yield Static("  ○  5/5  Encrypted Tunnel       waiting...", id="st-tunnel", classes="boot-stage")
                    yield Static("", id="boot-hw-line")
                    yield RichLog(id="boot-raw-log", highlight=False, markup=False, wrap=True, min_width=1)

            # --- 1. MONITOR VIEW ---
            with Container(id="monitor"):
                with Grid(id="monitor-grid"):
                    with Vertical(id="card-inference", classes="card"):
                        yield Static("", id="inf-hero")
                        yield BrailleGraph(id="graph-tps", palette="speed", min_ceil=20.0)
                        yield PrecisionGauge("KV Cache", id="gauge-kv", label_width=10, right_width=22)

                    with Vertical(id="card-hardware", classes="card"):
                        yield BrailleGraph(id="graph-gpu", fixed_max=100.0, palette="thermal")
                        with Vertical(id="hw-gauges"):
                            yield PrecisionGauge("VRAM", id="gauge-vram", label_width=8, right_width=22)
                            yield PrecisionGauge("RAM", id="gauge-ram", label_width=8, right_width=22)
                            yield PrecisionGauge("CPU", id="gauge-cpu", label_width=8, right_width=22)
                            yield PrecisionGauge("Disk", id="gauge-disk", label_width=8, right_width=22)

                    with Vertical(id="card-endpoint", classes="card"):
                        yield Static("", id="endpoint-info")
                        with Horizontal(classes="btn-row"):
                            yield Button("OpenCode", id="btn-opencode", classes="act-btn -accent")
                            yield Button("Browser UI", id="btn-browser", classes="act-btn")
                            yield Button("Copy Key", id="btn-copy-key", classes="act-btn")
                            yield Button("Copy URL", id="btn-copy-url", classes="act-btn")
                        with Horizontal(classes="btn-row"):
                            yield Button("Reveal Key", id="btn-reveal-key", classes="act-btn")
                            yield Button("Reconnect", id="btn-reconnect", classes="act-btn")
                            yield Button("Pause Idle", id="btn-pause-idle", classes="act-btn")

                    with Vertical(id="card-activity", classes="card"):
                        yield RichLog(id="activity-log", highlight=False, markup=True, wrap=True, min_width=1)

            # --- 2. CHAT VIEW ---
            with Container(id="chat"):
                with Vertical(id="view-chat"):
                    with Horizontal(id="chat-toolbar"):
                        yield Static("Private direct tunnel · zero tools · zero internet", id="chat-mode-lbl")
                        yield Button(f"Temp: {self.chat_temp:.1f}", id="btn-chat-temp", classes="act-btn")
                        yield Button(
                            "Thinking: On" if self.show_thinking else "Thinking: Off",
                            id="btn-chat-think",
                            classes="act-btn",
                        )
                        yield Button("Clear", id="btn-chat-clear", classes="act-btn")
                        yield Button("Export .md", id="btn-chat-export", classes="act-btn")
                    yield VerticalScroll(id="chat-scroll")
                    with Horizontal(id="chat-input-row"):
                        yield Input(
                            placeholder="Message model directly over encrypted tunnel (Enter to send, Esc to abort)...",
                            id="chat-input",
                        )
                        yield Button("Send", id="chat-send-btn", classes="act-btn -accent")

            # --- 3. MODELS VIEW ---
            with Container(id="models"):
                with Vertical(id="view-models"):
                    with Vertical(id="card-model-table", classes="card"):
                        yield DataTable(id="models-table", cursor_type="row")
                    with Vertical(id="card-hotswap", classes="card"):
                        yield Static(
                            "Hot-swap loads a new model on your active Colab GPU without re-queuing.",
                            id="hotswap-hint",
                        )
                        with Horizontal(id="hotswap-custom-row"):
                            yield Input(placeholder="Custom HF repo (e.g. org/model-GGUF)", id="custom-repo-in")
                            yield Input(placeholder="Quant dir or .gguf", id="custom-quant-in")
                            yield Button("Hot-Swap Selected", id="btn-swap-selected", classes="act-btn -accent")
                            yield Button("Hot-Swap Custom", id="btn-swap-custom", classes="act-btn")
                        yield Static("", id="hotswap-status")
                        yield PrecisionGauge("Swap", id="hotswap-gauge", label_width=8, right_width=26)

            # --- 4. LOGS VIEW ---
            with Container(id="logs"):
                with Vertical(id="view-logs"):
                    with Horizontal(id="logs-toolbar"):
                        yield Input(placeholder="Filter log lines...", id="log-filter-in")
                        yield Button("Source: llama-server", id="btn-log-source", classes="act-btn")
                        yield Button("Follow: On", id="btn-log-follow", classes="act-btn")
                        yield Button("Copy", id="btn-log-copy", classes="act-btn")
                    with Vertical(id="card-logs", classes="card"):
                        yield RichLog(id="engine-log-view", highlight=False, markup=False, wrap=True, min_width=1)

            # --- 5. CONFIG VIEW ---
            with Container(id="config"):
                with Grid(id="config-grid"):
                    with Vertical(id="card-prefs", classes="card"):
                        with Horizontal(classes="cfg-row"):
                            yield Static("Color Theme", classes="cfg-label")
                            yield Select(
                                [(t, t) for t in THEME_NAMES],
                                value=self.settings.get("theme", "graphite") if self.settings.get("theme") in THEME_NAMES else "graphite",
                                allow_blank=False,
                                id="cfg-theme",
                                classes="cfg-control",
                            )
                        with Horizontal(classes="cfg-row"):
                            yield Static("Idle Auto-Shutdown", classes="cfg-label")
                            idle_val = str(self.settings.get("idle_minutes", 30))
                            if idle_val not in ("0", "15", "30", "60", "120"):
                                idle_val = "30"
                            yield Select(
                                [("Off", "0"), ("15 minutes", "15"), ("30 minutes", "30"), ("60 minutes", "60"), ("120 minutes", "120")],
                                value=idle_val,
                                allow_blank=False,
                                id="cfg-idle",
                                classes="cfg-control",
                            )
                        with Horizontal(classes="cfg-row"):
                            yield Static("Auto-open OpenCode", classes="cfg-label")
                            yield Switch(value=bool(self.settings.get("auto_open_opencode", True)), id="cfg-auto-open")
                        with Horizontal(classes="cfg-row"):
                            yield Static("Chat System Prompt", classes="cfg-label")
                            yield Input(
                                value=str(self.settings.get("system_prompt", "")),
                                placeholder="Optional system prompt for Quick Chat",
                                id="cfg-sysprompt",
                                classes="cfg-control",
                            )

                    with Vertical(id="card-cu", classes="card"):
                        yield Static("", id="cu-summary")
                        with Horizontal(classes="btn-row"):
                            yield Button("Refresh CU", id="btn-refresh-cu", classes="act-btn")
                            yield Button("Reconnect", id="btn-cfg-reconnect", classes="act-btn")
                            yield Button("Stop VM & Quit", id="btn-cfg-quit", classes="act-btn -danger")

        yield KeyFooter(id="key-footer")

    def on_mount(self) -> None:
        for theme in THEMES:
            self.register_theme(theme)
        chosen = self.settings.get("theme", "graphite")
        self.theme = chosen if chosen in THEME_NAMES else "graphite"

        # Configure embedded border titles/subtitles (btop/lazygit signature)
        self.query_one("#boot-card").border_title = "Startup Pipeline"
        self.query_one("#boot-card").border_subtitle = f"colab-llm {__version__}"
        self.query_one("#card-inference").border_title = "Inference"
        self.query_one("#card-hardware").border_title = "GPU"
        self.query_one("#card-endpoint").border_title = "Endpoint"
        self.query_one("#card-activity").border_title = "Activity"
        self.query_one("#card-model-table").border_title = "Abliterated Presets"
        self.query_one("#card-hotswap").border_title = "Hot-Swap"
        self.query_one("#card-logs").border_title = "llama-server.log"
        self.query_one("#card-prefs").border_title = "Preferences"
        self.query_one("#card-cu").border_title = "Compute Units & Runtime"

        self.query_one("#tab-strip").display = False
        self._refresh_footer()
        self._init_models_table()
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(3.0, connect=2.0),
            limits=httpx.Limits(max_keepalive_connections=6, max_connections=12),
        )

        # Start boot pipeline or demo mode
        if self.demo:
            self._start_demo()
        else:
            self._boot_worker()

        # Timers
        self.set_interval(1.0, self._tick_telemetry)
        self.set_interval(2.0, self._tick_logs)
        self.set_interval(60.0, self._tick_usage)

    async def on_unmount(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    # -----------------------------------------------------------------------
    # Logging & Helpers
    # -----------------------------------------------------------------------

    def log_activity(self, msg: str, level: str = "info") -> None:
        ts = time.strftime("%H:%M:%S")
        color = {
            "ok": "#3fb950",
            "warn": "#d29922",
            "err": "#f85149",
            "accent": "#58a6ff",
        }.get(level, "#c9d1d9")
        try:
            log_w = self.query_one("#activity-log", RichLog)
            log_w.write(f"[#6e7681]{ts}[/]  [{color}]{msg}[/]")
        except Exception:
            pass

    def _set_stage(self, wid: str, idx: str, title: str, status: str, detail: str) -> None:
        sym_map = {
            "pending": ("○", "#6e7681"),
            "running": ("◌", "#d29922"),
            "done": ("✓", "#3fb950"),
            "error": ("×", "#f85149"),
        }
        sym, col = sym_map.get(status, ("○", "#6e7681"))
        t = Text()
        t.append(f"  {sym}  ", style=f"bold {col}")
        t.append(f"{idx}  ", style="#6e7681")
        t.append(f"{title:<22}", style="bold #e6edf3" if status in ("running", "done") else "#8b949e")
        t.append(detail, style=col if status in ("error", "done") else "#c9d1d9")
        self.query_one(f"#{wid}", Static).update(t)

    def _refresh_footer(self) -> None:
        footer = self.query_one("#key-footer", KeyFooter)
        if not self.is_ready:
            footer.set_hints([
                ("d", "toggle raw log"),
                ("ctrl+p", "commands"),
                ("q / ctrl+c", "cancel & stop"),
            ])
            return
        if self.active_tab == "chat":
            footer.set_hints([
                ("1-5", "views"),
                ("enter", "send"),
                ("esc", "abort / unfocus"),
                ("ctrl+p", "commands"),
                ("q", "quit & stop vm"),
            ])
        else:
            footer.set_hints([
                ("1-5", "views"),
                ("o", "opencode"),
                ("b", "browser"),
                ("c", "copy key"),
                ("r", "reconnect"),
                ("p", "idle guard"),
                ("ctrl+p", "commands"),
                ("q", "quit & stop vm"),
            ])

    def _update_endpoint_card(self) -> None:
        masked_key = self.api_key if self.key_revealed else (self.api_key[:12] + "•" * 16 + self.api_key[-4:])
        t = Text()
        rows = [
            ("API      ", f"http://127.0.0.1:{self.port}/v1", "#e6edf3"),
            ("Chat UI  ", f"http://127.0.0.1:{self.port}", "#58a6ff"),
            ("API Key  ", masked_key, "#c9d1d9"),
            ("Model    ", f"{self.plan.alias} ({self.plan.quant})", "#e6edf3"),
            ("OpenCode ", f"Colab GPU (Abliterated) -> {self.plan.display_name}", "#8b949e"),
        ]
        for idx, (k, v, col) in enumerate(rows):
            t.append(k, style="#6e7681")
            t.append(v, style=col)
            if idx < len(rows) - 1:
                t.append("\n")
        self.query_one("#endpoint-info", Static).update(t)

        lat = f"tunnel {self.tunnel_latency_ms:.0f}ms · encrypted" if self.tunnel_latency_ms is not None else "tunnel connecting..."
        self.query_one("#card-endpoint").border_subtitle = lat

    def _update_cu_summary(self) -> None:
        spec = GPU_SPECS.get(self.gpu_used.upper(), {})
        rate = self.usage.rate_per_hr if (self.usage.rate_per_hr and self.usage.rate_per_hr > 0) else spec.get("cu_per_hr", 0.0)
        elapsed_hr = (time.time() - self.start_ts) / 3600.0
        est_burn = elapsed_hr * rate
        hrs_left = self.usage.est_hours_left(fallback_rate=rate)

        bal_str = f"{self.usage.balance:.2f} CU" if self.usage.balance is not None else "--"
        hrs_str = f"~{hrs_left:.1f} hours" if hrs_left is not None else "--"
        rate_str = f"{rate:.2f} CU/hr" if rate else "--"

        t = Text()
        rows = [
            ("Balance            ", bal_str, "bold #3fb950"),
            ("Burn Rate          ", rate_str, "#e6edf3"),
            ("Est. Session Burn  ", f"{est_burn:.3f} CU", "#d29922"),
            ("Est. Time Left     ", hrs_str, "#e6edf3"),
            ("Active Assignments ", str(self.usage.active_assignments), "#e6edf3"),
            ("Active GPU         ", f"{self.gpu_used or '--'} ({spec.get('label', 'Colab')})", "#e6edf3"),
            ("Model / Quant      ", f"{self.plan.model_key} · {self.plan.quant}", "#c9d1d9"),
            ("Context / KV Cache ", f"{self.plan.ctx_size:,} tok · {self.plan.kv_cache_type}", "#c9d1d9"),
            ("Local API Port     ", f"127.0.0.1:{self.port}", "#8b949e"),
        ]
        for idx, (k, v, col) in enumerate(rows):
            t.append(k, style="#6e7681")
            t.append(v, style=col)
            if idx < len(rows) - 1:
                t.append("\n")
        self.query_one("#cu-summary", Static).update(t)

    def _init_models_table(self) -> None:
        table = self.query_one("#models-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Preset", "Model", "Arch", "Quant", "Ctx", "Size", "Fit")
        for key, m in MODELS.items():
            plan = resolve_runtime_plan(key, self.gpu_used or "A100")
            code, lbl = gpu_compatibility(key, self.gpu_used or "A100")
            fit_text = Text(
                ("✓ " if code == "ok" else ("▲ " if code == "warn" else "× ")) + lbl,
                style="#3fb950" if code == "ok" else ("#d29922" if code == "warn" else "#f85149"),
            )
            active_mark = "▸ " if key == self.plan.model_key else "  "
            table.add_row(
                f"{active_mark}{key}",
                m["display_name"],
                m.get("arch", ""),
                short_quant(plan.quant),
                f"{plan.ctx_size // 1024}K",
                f"~{plan.expected_gb:.0f} GB" if plan.expected_gb else "--",
                fit_text,
                key=key,
            )

    def _enter_monitor(self, reconnected: bool = False) -> None:
        self.is_ready = True
        self.last_activity_ts = time.time()
        self.query_one("#tab-strip").display = True
        self.query_one("#main-switcher", ContentSwitcher).current = "monitor"
        self.query_one("#tab-strip", TabStrip).set_active("monitor")
        self.active_tab = "monitor"
        self._init_models_table()
        self._update_endpoint_card()
        self._update_cu_summary()
        self._refresh_footer()
        self.query_one("#card-inference").border_subtitle = f"ctx {self.plan.ctx_size // 1024}K · kv {self.plan.kv_cache_type} · slot 1/1"
        if reconnected:
            self.log_activity(f"Reconnected to live {self.gpu_used} runtime ({self.plan.alias})", "ok")
        else:
            self.log_activity(f"Runtime live on {self.gpu_used} · {self.plan.alias} ({self.plan.quant})", "ok")

        if not self.demo and not self.no_open and self.settings.get("auto_open_opencode", True):
            if launch_opencode_desktop():
                self.log_activity("Launched OpenCode Desktop", "accent")
        self.call_later(self._tick_telemetry)

    # -----------------------------------------------------------------------
    # Demo Mode (safe offline visual verification)
    # -----------------------------------------------------------------------

    def _start_demo(self) -> None:
        self.gpu_used = "A100"
        self.plan = resolve_runtime_plan(self.model_key, "A100", quant_override=self.quant_override, ctx_override=self.ctx_override)
        self.allocated = False
        self.tunnel_latency_ms = 14.0
        self._enter_monitor(reconnected=False)
        self.log_activity("Demo mode active (simulated telemetry, 0 Colab sessions)", "warn")
        # Seed smooth sample history for visual richness
        gtps = self.query_one("#graph-tps", BrailleGraph)
        ggpu = self.query_one("#graph-gpu", BrailleGraph)
        for v in [0, 0, 18, 64, 88, 91, 93, 90, 89, 92, 87, 45, 0, 0, 22, 78, 91, 94, 92, 91]:
            gtps.push(v)
        for v in [8, 10, 42, 78, 92, 94, 91, 88, 90, 89, 76, 35, 12, 9, 44, 81, 93, 95, 91, 89]:
            ggpu.push(v)
        self.last_gen_tps = 91.4
        self.peak_gen_tps = 94.2
        self.last_prm_tps = 1420.0
        self.last_ttft_s = 0.34
        self.total_gen_tok = 18420
        self.total_prm_tok = 42100

    # -----------------------------------------------------------------------
    # Boot Worker (Parallel Startup + Instant Reconnect)
    # -----------------------------------------------------------------------

    @work(thread=True, exclusive=True, group="boot")
    def _boot_worker(self) -> None:
        try:
            # Query initial CU balance in parallel
            def _fetch_initial_usage():
                u = fetch_colab_usage()
                self.usage = u
                if self.start_balance is None and u.balance is not None:
                    self.start_balance = u.balance
                self.call_from_thread(self._update_cu_summary)

            # 1. Try instant reconnect (~2s!) before allocating anything new
            self.call_from_thread(self._set_stage, "st-provision", "1/5", "Provision GPU", "running", "Checking for live session...")
            existing = try_reconnect_existing(
                requested_model=self.model_key,
                requested_gpu=self.gpu_pref,
                port=self.port,
                fresh=self.fresh,
            )
            if existing is not None:
                self.allocated = True
                self.api_key = existing["api_key"]
                self.tunnel_pid = existing.get("tunnel_pid")
                self.gpu_used = existing.get("gpu_used") or existing.get("gpu_requested") or "A100"
                self.plan = resolve_runtime_plan(
                    self.model_key,
                    self.gpu_used,
                    quant_override=existing.get("quant") or self.quant_override,
                    ctx_override=existing.get("ctx_size") or self.ctx_override,
                )
                update_opencode_config(self.port, self.api_key, self.plan)
                _fetch_initial_usage()
                self.call_from_thread(self._enter_monitor, True)
                return

            # 2. Provision GPU
            kill_existing_tunnel()
            preset = MODELS[self.model_key]
            allow_l4 = bool(preset.get("l4_quant")) or bool(self.quant_override)
            allow_t4 = bool(preset.get("t4_quant")) or bool(self.quant_override)

            def on_prov(ev: dict) -> None:
                st = ev.get("status", "running")
                msg = ev.get("msg", "")
                self.call_from_thread(
                    self._set_stage,
                    "st-provision",
                    "1/5",
                    "Provision GPU",
                    "done" if st == "done" else "running",
                    msg,
                )
                self.call_from_thread(self._append_boot_log, msg)

            gpu_used, _ = provision_gpu(
                self.gpu_pref,
                allow_l4_fallback=allow_l4,
                allow_t4_fallback=allow_t4,
                on_event=on_prov,
            )
            self.allocated = True
            self.gpu_used = gpu_used
            self.plan = resolve_runtime_plan(
                self.model_key,
                gpu_used,
                quant_override=self.quant_override,
                ctx_override=self.ctx_override,
            )
            _fetch_initial_usage()

            if self.plan.auto_note:
                self.call_from_thread(self._append_boot_log, self.plan.auto_note)

            # 3. Run parallel remote bootstrap (llama.cpp + model weights concurrently!)
            def on_evt(ev: dict) -> None:
                stage = ev.get("stage")
                msg = ev.get("msg", "")
                st = ev.get("status", "running")
                if stage == "hardware":
                    self.call_from_thread(self.query_one("#boot-hw-line", Static).update, f"  Hardware: {msg}")
                elif stage == "engine":
                    self.call_from_thread(self._set_stage, "st-engine", "2/5", "Inference Engine", st, msg)
                elif stage == "model_dl":
                    pct = float(ev.get("pct", 0.0))
                    gb = float(ev.get("gb", 0.0))
                    exp = float(ev.get("expected_gb", 0.0))
                    mbs = float(ev.get("mbs", 0.0))
                    eta = ev.get("eta_s")
                    eta_str = f" · ETA {fmt_mmss(eta)}" if eta else ""
                    right = f"{gb:.1f}/{exp:.1f} GB · {mbs:.0f} MB/s" if exp > 0 else f"{gb:.1f} GB · {mbs:.0f} MB/s"
                    self.call_from_thread(self._set_stage, "st-model", "3/5", "Model Weights", st, msg + eta_str)
                    self.call_from_thread(self.query_one("#boot-dl-gauge", PrecisionGauge).set_value, pct, right)
                elif stage == "vram_load":
                    pct = float(ev.get("pct", 0.0))
                    vu = ev.get("vram_used_gb")
                    vt = ev.get("vram_total_gb")
                    right = f"{vu:.1f} / {vt:.1f} GB ({pct:.0f}%)" if (vu is not None and vt) else f"{pct:.0f}%"
                    self.call_from_thread(self._set_stage, "st-vram", "4/5", "VRAM Load & Warmup", st, msg)
                    self.call_from_thread(self.query_one("#boot-vram-gauge", PrecisionGauge).set_value, pct, right)
                elif stage == "error":
                    self.call_from_thread(self._append_boot_log, msg + "\n" + ev.get("log", ""))

            run_remote_bootstrap(
                self.plan,
                port=self.port,
                stats_port=self.stats_port,
                api_key=self.api_key,
                on_event=on_evt,
                on_raw_line=lambda ln: self.call_from_thread(self._append_boot_log, ln),
            )

            # 4. Open encrypted SSH tunnel cleanly after bootstrap (avoids kernel contention with colab exec)
            self.call_from_thread(self._set_stage, "st-tunnel", "5/5", "Encrypted Tunnel", "running", f"Connecting on 127.0.0.1:{self.port}...")
            self.tunnel_pid = start_ssh_tunnel(self.port, self.stats_port)
            t0 = time.time()
            wait_for_local_server(self.port, self.api_key, self.tunnel_pid, timeout_s=45)
            self.tunnel_latency_ms = round((time.time() - t0) * 1000.0, 1)
            self.call_from_thread(
                self._set_stage,
                "st-tunnel",
                "5/5",
                "Encrypted Tunnel",
                "done",
                f"Connected on 127.0.0.1:{self.port}",
            )

            update_opencode_config(self.port, self.api_key, self.plan)
            save_state({
                "session": SESSION_NAME,
                "model": self.plan.model_key,
                "alias": self.plan.alias,
                "quant": self.plan.quant,
                "ctx_size": self.plan.ctx_size,
                "gpu_used": self.gpu_used,
                "gpu_requested": self.gpu_pref,
                "port": self.port,
                "stats_port": self.stats_port,
                "api_key": self.api_key,
                "tunnel_pid": self.tunnel_pid,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            self.call_from_thread(self._enter_monitor, False)

        except Exception as exc:
            self.call_from_thread(self._on_boot_failed, str(exc))

    def _append_boot_log(self, text: str) -> None:
        try:
            self.query_one("#boot-raw-log", RichLog).write(text)
        except Exception:
            pass

    def _on_boot_failed(self, err: str) -> None:
        self.query_one("#top-bar", TopStatusBar).update_status(status="ERROR")
        self.query_one("#boot-header", Static).update(Text(f"Startup failed: {err.splitlines()[0]}", style="bold #f85149"))
        raw = self.query_one("#boot-raw-log", RichLog)
        raw.add_class("-visible")
        raw.write(err)
        self.notify("Startup failed — press q to clean up and exit", severity="error", timeout=10)

    # -----------------------------------------------------------------------
    # Live 1Hz Telemetry, Auto-Heal Tunnel & Idle Guard
    # -----------------------------------------------------------------------

    async def _tick_telemetry(self) -> None:
        if self.is_shutting_down:
            return

        uptime_str = fmt_duration(time.time() - self.start_ts)
        spec = GPU_SPECS.get(self.gpu_used.upper(), {})
        rate = self.usage.rate_per_hr if (self.usage.rate_per_hr and self.usage.rate_per_hr > 0) else spec.get("cu_per_hr", 0.0)
        hrs_left = self.usage.est_hours_left(fallback_rate=rate)
        cu_txt = (
            f"{self.usage.balance:.1f} CU (~{hrs_left:.0f}h)"
            if (self.usage.balance is not None and hrs_left is not None)
            else (f"{self.usage.balance:.1f} CU" if self.usage.balance is not None else "-- CU")
        )

        # Idle timer calculation
        idle_mins = int(self.settings.get("idle_minutes", 30))
        idle_txt = ""
        idle_warn = False
        if self.is_ready and idle_mins > 0 and not self.idle_paused and not self.is_hotswapping:
            remaining = (idle_mins * 60) - (time.time() - self.last_activity_ts)
            if remaining <= 0 and not self.demo:
                self.log_activity("Idle timeout reached — initiating automatic shutdown", "warn")
                self._begin_shutdown()
                return
            idle_txt = f"idle {fmt_mmss(max(0, remaining))}"
            if remaining <= 60:
                idle_warn = True
                banner = self.query_one("#idle-banner", Static)
                banner.update(f"▲  Idle auto-shutdown in {int(remaining)}s — press [p] to pause or send a message to keep alive")
                banner.add_class("-visible")
            else:
                self.query_one("#idle-banner", Static).remove_class("-visible")
        else:
            self.query_one("#idle-banner", Static).remove_class("-visible")
            if self.is_ready and self.idle_paused:
                idle_txt = "idle paused"

        top = self.query_one("#top-bar", TopStatusBar)
        if not self.is_ready:
            top.update_status(
                status="BOOT",
                gpu=self.gpu_used or self.gpu_pref.upper(),
                model=self.plan.model_key,
                quant=self.plan.quant,
                cu_text=cu_txt,
                idle_text="",
                uptime=uptime_str,
            )
            return

        if self.demo:
            # Smooth realistic demo animation
            busy = random.random() < 0.35 or self.chat_streaming
            tps = round(random.uniform(86.0, 95.0), 1) if busy else 0.0
            gpu_u = round(random.uniform(76.0, 96.0), 1) if busy else round(random.uniform(4.0, 12.0), 1)
            if tps > 0:
                self.last_gen_tps = tps
                self.peak_gen_tps = max(self.peak_gen_tps, tps)
                self.total_gen_tok += int(tps)
            self.query_one("#graph-tps", BrailleGraph).push(tps)
            self.query_one("#graph-gpu", BrailleGraph).push(gpu_u)
            self._render_monitor_metrics(
                gpu_name="NVIDIA A100-SXM4-40GB",
                gpu_temp=63.0 if busy else 41.0,
                gpu_pwr=214.0 if busy else 52.0,
                clock_sm=1410.0 if busy else 210.0,
                vram_u=31.2,
                vram_t=40.0,
                ram_u=14.8,
                ram_t=83.5,
                cpu_pct=16.4 if busy else 3.2,
                cpu_cores=12,
                disk_u=42.1,
                disk_t=235.7,
                kv_pct=14.2,
                req_active=1 if busy else 0,
            )
            top.update_status(
                status="IDLE_WARN" if idle_warn else ("GENERATING" if busy else "READY"),
                gpu="A100 40GB",
                model=self.plan.model_key,
                quant=self.plan.quant,
                cu_text=cu_txt,
                idle_text=idle_txt,
                uptime=uptime_str,
            )
            return

        if self.is_hotswapping:
            top.update_status(status="HOTSWAP", gpu=self.gpu_used, model=self.plan.model_key, quant=self.plan.quant, cu_text=cu_txt, idle_text="", uptime=uptime_str)
            return

        # Fetch /stats and /metrics concurrently over persistent keep-alive HTTP/1.1 client
        assert self._http is not None
        t0 = time.perf_counter()
        hw: dict | None = None
        lm: dict[str, float] = {}
        try:
            r_stats, r_metrics = await asyncio.gather(
                self._http.get(f"http://127.0.0.1:{self.stats_port}/stats"),
                self._http.get(
                    f"http://127.0.0.1:{self.port}/metrics",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                ),
                return_exceptions=True,
            )
            if isinstance(r_stats, httpx.Response) and r_stats.status_code == 200:
                hw = r_stats.json()
            if isinstance(r_metrics, httpx.Response) and r_metrics.status_code == 200:
                lm = parse_prometheus_metrics(r_metrics.text)
                self.tunnel_latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                self.consecutive_misses = 0
            else:
                self.consecutive_misses += 1
        except Exception:
            self.consecutive_misses += 1

        # Self-healing tunnel watchdog
        if (not pid_alive(self.tunnel_pid) or self.consecutive_misses >= 5) and not self.reconnecting:
            self.reconnecting = True
            self.log_activity("SSH tunnel dropped — auto-reconnecting...", "warn")
            top.update_status(status="RECONNECT", gpu=self.gpu_used, model=self.plan.model_key, quant=self.plan.quant, cu_text=cu_txt, idle_text=idle_txt, uptime=uptime_str)
            self._reconnect_tunnel_worker()
            return

        # Parse llama.cpp metrics & live token rate deltas
        gen_tok = lm.get("llamacpp:tokens_predicted_total", 0.0)
        gen_sec = lm.get("llamacpp:tokens_predicted_seconds_total", 0.0)
        prm_tok = lm.get("llamacpp:prompt_tokens_total", 0.0)
        prm_sec = lm.get("llamacpp:prompt_seconds_total", 0.0)
        req_active = int(lm.get("llamacpp:requests_processing", 0.0))
        kv_pct = lm.get("llamacpp:kv_cache_usage_ratio", 0.0) * 100.0

        d_gen_tok = gen_tok - self.prev_gen_tok
        d_gen_sec = gen_sec - self.prev_gen_sec
        live_tps = 0.0
        if d_gen_tok > 0 and d_gen_sec > 0:
            live_tps = d_gen_tok / d_gen_sec
            self.last_gen_tps = live_tps
            self.peak_gen_tps = max(self.peak_gen_tps, live_tps)
            self.last_activity_ts = time.time()
        elif req_active > 0 and lm.get("llamacpp:predicted_tokens_seconds", 0.0) > 0:
            live_tps = lm["llamacpp:predicted_tokens_seconds"]
            self.last_gen_tps = live_tps
            self.peak_gen_tps = max(self.peak_gen_tps, live_tps)
            self.last_activity_ts = time.time()

        d_prm_tok = prm_tok - self.prev_prm_tok
        d_prm_sec = prm_sec - self.prev_prm_sec
        if d_prm_tok > 0 and d_prm_sec > 0:
            self.last_prm_tps = d_prm_tok / d_prm_sec
            self.last_activity_ts = time.time()
        elif lm.get("llamacpp:prompt_tokens_seconds", 0.0) > 0:
            self.last_prm_tps = lm["llamacpp:prompt_tokens_seconds"]

        # Log completion transitions cleanly in Activity feed
        if self.req_active > 0 and req_active == 0 and d_gen_tok >= 0:
            self.log_activity(f"Request finished · {self.last_gen_tps:.1f} tok/s · {int(gen_tok):,} tot tok", "ok")

        self.prev_gen_tok, self.prev_gen_sec = gen_tok, gen_sec
        self.prev_prm_tok, self.prev_prm_sec = prm_tok, prm_sec
        self.total_gen_tok = int(gen_tok)
        self.total_prm_tok = int(prm_tok)
        self.req_active = req_active
        self.kv_ratio = kv_pct

        gpu = (hw or {}).get("gpu") or {}
        gpu_util = float(gpu.get("util_pct", 0.0))
        self.query_one("#graph-tps", BrailleGraph).push(live_tps)
        self.query_one("#graph-gpu", BrailleGraph).push(gpu_util)

        self._render_monitor_metrics(
            gpu_name=str(gpu.get("name", self.gpu_used or "GPU")),
            gpu_temp=float(gpu.get("temp_c", 0.0)),
            gpu_pwr=gpu.get("power_w"),
            clock_sm=gpu.get("clock_sm_mhz"),
            vram_u=float(gpu.get("vram_used_gb", 0.0)),
            vram_t=float(gpu.get("vram_total_gb", 0.0)),
            ram_u=float((hw or {}).get("ram_used_gb", 0.0)),
            ram_t=float((hw or {}).get("ram_total_gb", 0.0)),
            cpu_pct=float((hw or {}).get("cpu_pct", 0.0)),
            cpu_cores=int((hw or {}).get("cpu_cores", 0)),
            disk_u=float((hw or {}).get("disk_used_gb", 0.0)),
            disk_t=float((hw or {}).get("disk_total_gb", 0.0)),
            kv_pct=kv_pct,
            req_active=req_active,
        )

        self._update_endpoint_card()
        st_badge = "IDLE_WARN" if idle_warn else ("GENERATING" if req_active > 0 else "READY")
        vram_t = float(gpu.get("vram_total_gb", 0.0))
        gpu_hdr = f"{self.gpu_used} {vram_t:.0f}GB" if vram_t > 0 else self.gpu_used
        top.update_status(
            status=st_badge,
            gpu=gpu_hdr,
            model=self.plan.model_key,
            quant=self.plan.quant,
            cu_text=cu_txt,
            idle_text=idle_txt,
            uptime=uptime_str,
        )

    def _render_monitor_metrics(
        self,
        *,
        gpu_name: str,
        gpu_temp: float,
        gpu_pwr: float | None,
        clock_sm: float | None,
        vram_u: float,
        vram_t: float,
        ram_u: float,
        ram_t: float,
        cpu_pct: float,
        cpu_cores: int,
        disk_u: float,
        disk_t: float,
        kv_pct: float,
        req_active: int,
    ) -> None:
        # Inference hero readout
        hero = Text()
        tps_col = "#3fb950" if self.last_gen_tps > 0 else "#8b949e"
        hero.append(f"{self.last_gen_tps:6.1f} tok/s", style=f"bold {tps_col}")
        hero.append("   peak ", style="#6e7681")
        hero.append(f"{self.peak_gen_tps:.1f}", style="#e6edf3")
        hero.append("   prompt ", style="#6e7681")
        hero.append(f"{self.last_prm_tps:.0f} t/s", style="#d29922")
        if self.last_ttft_s > 0:
            hero.append("   ttft ", style="#6e7681")
            hero.append(f"{self.last_ttft_s:.2f}s", style="#58a6ff")
        hero.append("\n")
        hero.append("gen ", style="#6e7681")
        hero.append(f"{self.total_gen_tok:,}", style="#e6edf3")
        hero.append("   prompt ", style="#6e7681")
        hero.append(f"{self.total_prm_tok:,}", style="#c9d1d9")
        hero.append("   active ", style="#6e7681")
        hero.append(str(req_active), style="bold #58a6ff" if req_active > 0 else "#8b949e")
        self.query_one("#inf-hero", Static).update(hero)

        kv_tok_est = int((kv_pct / 100.0) * self.plan.ctx_size)
        self.query_one("#gauge-kv", PrecisionGauge).set_value(
            kv_pct,
            f"{kv_tok_est:,} / {self.plan.ctx_size // 1024}K ({kv_pct:4.1f}%)",
        )

        # Hardware panel title/subtitle + gauges
        hw_card = self.query_one("#card-hardware")
        hw_card.border_title = f"GPU · {gpu_name}"
        sub_parts = [f"{gpu_temp:.0f}°C"]
        if gpu_pwr is not None:
            sub_parts.append(f"{gpu_pwr:.0f}W")
        if clock_sm is not None and clock_sm > 0:
            sub_parts.append(f"{clock_sm:.0f}MHz")
        hw_card.border_subtitle = " · ".join(sub_parts)

        vram_pct = (vram_u / vram_t * 100.0) if vram_t > 0 else 0.0
        ram_pct = (ram_u / ram_t * 100.0) if ram_t > 0 else 0.0
        disk_pct = (disk_u / disk_t * 100.0) if disk_t > 0 else 0.0

        self.query_one("#gauge-vram", PrecisionGauge).set_value(vram_pct, f"{vram_u:4.1f}/{vram_t:4.1f} GB ({vram_pct:3.0f}%)")
        self.query_one("#gauge-ram", PrecisionGauge).set_value(ram_pct, f"{ram_u:4.1f}/{ram_t:4.1f} GB ({ram_pct:3.0f}%)")
        self.query_one("#gauge-cpu", PrecisionGauge).set_value(cpu_pct, f"{cpu_pct:5.1f}% ({cpu_cores} cores)")
        self.query_one("#gauge-disk", PrecisionGauge).set_value(disk_pct, f"{disk_u:4.1f}/{disk_t:4.0f} GB ({disk_pct:3.0f}%)")

    async def _tick_logs(self) -> None:
        if not self.is_ready or self.active_tab != "logs" or not self.log_follow:
            return
        if self.demo:
            lines = [
                f"{time.strftime('%H:%M:%S')} srv  slot 0: idle (ctx=131072, kv=q8_0, flash_attn=on)",
                f"{time.strftime('%H:%M:%S')} srv  GET /metrics 200 OK (0.4ms)",
                f"{time.strftime('%H:%M:%S')} srv  prompt cache hit: reused 4096 prefix tokens",
            ]
        elif self.log_source == "tunnel":
            lines = TUNNEL_LOG.read_text().splitlines()[-300:] if TUNNEL_LOG.exists() else ["(no ssh tunnel log lines)"]
        else:
            assert self._http is not None
            try:
                r = await self._http.get(f"http://127.0.0.1:{self.stats_port}/logs?n=300")
                lines = r.text.splitlines() if r.status_code == 200 else []
            except Exception:
                return

        self._render_log_lines(lines)

    def _render_log_lines(self, lines: list[str]) -> None:
        flt = self.log_filter.strip().lower()
        filtered = [ln for ln in lines if flt in ln.lower()] if flt else lines
        if filtered == self._last_log_lines:
            return
        self._last_log_lines = filtered
        view = self.query_one("#engine-log-view", RichLog)
        view.clear()
        for ln in filtered[-250:]:
            view.write(ln)

    @work(thread=True, exclusive=True, group="usage")
    def _tick_usage(self) -> None:
        if self.demo or self.is_shutting_down:
            return
        u = fetch_colab_usage()
        if u.balance is not None:
            self.usage = u
            if self.start_balance is None:
                self.start_balance = u.balance
            self.call_from_thread(self._update_cu_summary)

    # -----------------------------------------------------------------------
    # Private Direct Terminal Chat (SSE Streaming)
    # -----------------------------------------------------------------------

    @work(exclusive=True, group="chat")
    async def _send_chat_message(self, prompt: str) -> None:
        self.chat_streaming = True
        self._chat_cancel = False
        self.last_activity_ts = time.time()
        send_btn = self.query_one("#chat-send-btn", Button)
        send_btn.label = "Stop"

        scroll = self.query_one("#chat-scroll", VerticalScroll)
        user_box = Vertical(classes="chat-msg chat-msg-user")
        await scroll.mount(user_box)
        await user_box.mount(Static(f"you · {time.strftime('%H:%M:%S')}", classes="chat-role"))
        await user_box.mount(Static(prompt))

        ai_box = Vertical(classes="chat-msg chat-msg-ai")
        await scroll.mount(ai_box)
        await ai_box.mount(Static(f"{self.plan.alias} · {time.strftime('%H:%M:%S')}", classes="chat-role"))
        think_w = Static("", classes="chat-think")
        think_w.display = False
        md_w = Markdown("◌ generating...")
        meta_w = Static("", classes="chat-meta")
        await ai_box.mount(think_w, md_w, meta_w)
        scroll.scroll_end(animate=False)

        self.chat_history.append({"role": "user", "content": prompt})
        msgs: list[dict[str, str]] = []
        sys_p = str(self.settings.get("system_prompt", "")).strip()
        if sys_p:
            msgs.append({"role": "system", "content": sys_p})
        msgs.extend(self.chat_history)

        t_start = time.perf_counter()
        t_first: float | None = None
        tok_count = 0
        answer_buf = ""
        think_buf = ""
        in_think_tag = False
        last_paint = 0.0

        try:
            if self.demo:
                sample = (
                    "This is the built-in private **Quick Chat** tab.\n\n"
                    "- Talks directly to `llama-server` over your encrypted SSH tunnel\n"
                    "- Zero MCP tools, zero web search, zero filesystem access\n"
                    "- Streams Markdown live with per-reply speed metrics"
                )
                for chunk in sample.split(" "):
                    if self._chat_cancel:
                        break
                    await asyncio.sleep(0.03)
                    if t_first is None:
                        t_first = time.perf_counter()
                    answer_buf += ("" if not answer_buf else " ") + chunk
                    tok_count += 1
                    await md_w.update(answer_buf)
                    scroll.scroll_end(animate=False)
            else:
                payload = {
                    "model": self.plan.alias,
                    "messages": msgs,
                    "temperature": self.chat_temp,
                    "stream": True,
                }
                async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as client:
                    async with client.stream(
                        "POST",
                        f"http://127.0.0.1:{self.port}/v1/chat/completions",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json=payload,
                    ) as resp:
                        if resp.status_code != 200:
                            err_body = (await resp.aread()).decode("utf-8", errors="replace")
                            raise RuntimeError(f"HTTP {resp.status_code}: {err_body[:200]}")

                        async for line in resp.aiter_lines():
                            if self._chat_cancel:
                                break
                            if not line.startswith("data: "):
                                continue
                            data_str = line[6:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                obj = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            choices = obj.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            r_piece = delta.get("reasoning_content") or ""
                            c_piece = delta.get("content") or ""
                            if not r_piece and not c_piece:
                                continue
                            if t_first is None:
                                t_first = time.perf_counter()
                            tok_count += 1
                            self.last_activity_ts = time.time()

                            if r_piece:
                                think_buf += r_piece
                            if c_piece:
                                # Handle inline <think>...</think> models smoothly
                                combined = c_piece
                                if "<think>" in combined:
                                    in_think_tag = True
                                    before, after = combined.split("<think>", 1)
                                    answer_buf += before
                                    combined = after
                                if in_think_tag:
                                    if "</think>" in combined:
                                        th, after = combined.split("</think>", 1)
                                        think_buf += th
                                        in_think_tag = False
                                        answer_buf += after
                                    else:
                                        think_buf += combined
                                else:
                                    answer_buf += combined

                            now = time.perf_counter()
                            if now - last_paint >= 0.06:
                                last_paint = now
                                if think_buf and self.show_thinking:
                                    think_w.display = True
                                    think_w.update("reasoning:\n" + think_buf.strip()[-1200:])
                                await md_w.update(answer_buf or "◌ thinking...")
                                scroll.scroll_end(animate=False)

            if think_buf and self.show_thinking:
                think_w.display = True
                think_w.update("reasoning:\n" + think_buf.strip())
            await md_w.update(answer_buf.strip() or "(aborted)")

            elapsed = max(0.01, time.perf_counter() - t_start)
            ttft = (t_first - t_start) if t_first is not None else elapsed
            gen_elapsed = max(0.01, time.perf_counter() - (t_first or t_start))
            tps = tok_count / gen_elapsed if tok_count > 0 else 0.0
            self.last_ttft_s = ttft
            meta_w.update(f"{tps:.1f} tok/s · {tok_count} chunks · ttft {ttft:.2f}s · total {elapsed:.1f}s")
            self.chat_history.append({"role": "assistant", "content": answer_buf.strip()})
            self.log_activity(f"Quick Chat reply · {tps:.1f} tok/s · ttft {ttft:.2f}s", "ok")
        except Exception as e:
            await md_w.update(f"**Error:** `{e}`")
            self.log_activity(f"Chat error: {e}", "err")
        finally:
            self.chat_streaming = False
            send_btn.label = "Send"
            scroll.scroll_end(animate=False)

    # -----------------------------------------------------------------------
    # Hot-Swap Model on Active GPU
    # -----------------------------------------------------------------------

    @work(thread=True, exclusive=True, group="hotswap")
    def _hotswap_worker(self, new_plan: RuntimePlan) -> None:
        if self.demo:
            self.plan = new_plan
            self.call_from_thread(self._init_models_table)
            self.call_from_thread(self._update_endpoint_card)
            self.call_from_thread(self._update_cu_summary)
            self.call_from_thread(self.notify, f"Demo hot-swapped to {new_plan.alias}", severity="information")
            return

        self.is_hotswapping = True
        self.call_from_thread(self.query_one("#hotswap-gauge", PrecisionGauge).add_class, "-visible")
        self.call_from_thread(self.query_one("#hotswap-status", Static).update, f"◌ Hot-swapping to {new_plan.alias} ({new_plan.quant}) on active {self.gpu_used}...")
        self.call_from_thread(self.log_activity, f"Hot-swap started -> {new_plan.alias} ({new_plan.quant})", "accent")

        try:
            def on_evt(ev: dict) -> None:
                st = ev.get("stage")
                msg = ev.get("msg", "")
                if st == "model_dl":
                    pct = float(ev.get("pct", 0.0))
                    self.call_from_thread(self.query_one("#hotswap-status", Static).update, f"◌ Downloading: {msg}")
                    self.call_from_thread(self.query_one("#hotswap-gauge", PrecisionGauge).set_value, pct, msg[:26])
                elif st == "vram_load":
                    pct = float(ev.get("pct", 0.0))
                    self.call_from_thread(self.query_one("#hotswap-status", Static).update, f"◌ Loading VRAM: {msg}")
                    self.call_from_thread(self.query_one("#hotswap-gauge", PrecisionGauge).set_value, pct, msg[:26])

            run_remote_bootstrap(
                new_plan,
                port=self.port,
                stats_port=self.stats_port,
                api_key=self.api_key,
                is_hotswap=True,
                on_event=on_evt,
            )
            self.plan = new_plan
            self.prev_gen_tok = 0.0
            self.prev_gen_sec = 0.0
            self.prev_prm_tok = 0.0
            self.prev_prm_sec = 0.0
            update_opencode_config(self.port, self.api_key, new_plan)
            save_state({
                "session": SESSION_NAME,
                "model": new_plan.model_key,
                "alias": new_plan.alias,
                "quant": new_plan.quant,
                "ctx_size": new_plan.ctx_size,
                "gpu_used": self.gpu_used,
                "gpu_requested": self.gpu_pref,
                "port": self.port,
                "stats_port": self.stats_port,
                "api_key": self.api_key,
                "tunnel_pid": self.tunnel_pid,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            self.call_from_thread(self._init_models_table)
            self.call_from_thread(self._update_endpoint_card)
            self.call_from_thread(self._update_cu_summary)
            self.call_from_thread(self.query_one("#card-inference").border_subtitle, f"ctx {new_plan.ctx_size // 1024}K · kv {new_plan.kv_cache_type} · slot 1/1")
            self.call_from_thread(self.query_one("#hotswap-status", Static).update, f"✓ Active: {new_plan.alias} ({new_plan.quant}) — OpenCode config updated")
            self.call_from_thread(self.log_activity, f"Hot-swap complete -> {new_plan.alias}", "ok")
            self.call_from_thread(self.notify, f"Switched to {new_plan.alias}", severity="information")
        except Exception as e:
            self.call_from_thread(self.query_one("#hotswap-status", Static).update, f"× Hot-swap failed: {e}")
            self.call_from_thread(self.log_activity, f"Hot-swap failed: {e}", "err")
            self.call_from_thread(self.notify, f"Hot-swap failed: {e}", severity="error")
        finally:
            self.is_hotswapping = False

    # -----------------------------------------------------------------------
    # Tunnel Reconnect Worker
    # -----------------------------------------------------------------------

    @work(thread=True, exclusive=True, group="tunnel")
    def _reconnect_tunnel_worker(self) -> None:
        if self.demo:
            self.reconnecting = False
            self.call_from_thread(self.notify, "Tunnel healthy (demo mode)")
            return
        try:
            kill_existing_tunnel()
            pid = start_ssh_tunnel(self.port, self.stats_port)
            self.tunnel_pid = pid
            wait_for_local_server(self.port, self.api_key, pid, timeout_s=30)
            self.consecutive_misses = 0
            self.call_from_thread(self.log_activity, "Encrypted SSH tunnel restored", "ok")
            self.call_from_thread(self.notify, "SSH tunnel reconnected")
        except Exception as e:
            self.call_from_thread(self.log_activity, f"Tunnel reconnect failed: {e}", "err")
            self.call_from_thread(self.notify, f"Reconnect failed: {e}", severity="error")
        finally:
            self.reconnecting = False

    # -----------------------------------------------------------------------
    # Navigation, Actions & Events
    # -----------------------------------------------------------------------

    def _typing_in_input(self) -> bool:
        return isinstance(self.focused, Input)

    def switch_tab(self, tab_id: str) -> None:
        if not self.is_ready:
            return
        self.active_tab = tab_id
        self.query_one("#main-switcher", ContentSwitcher).current = tab_id
        self.query_one("#tab-strip", TabStrip).set_active(tab_id)
        self._refresh_footer()
        if tab_id == "chat":
            self.query_one("#chat-input", Input).focus()
        elif tab_id == "config":
            self._update_cu_summary()

    def on_tab_item_selected(self, event: TabItem.Selected) -> None:
        self.switch_tab(event.tab_id)

    def action_tab_1(self) -> None:
        if not self._typing_in_input():
            self.switch_tab("monitor")

    def action_tab_2(self) -> None:
        if not self._typing_in_input():
            self.switch_tab("chat")

    def action_tab_3(self) -> None:
        if not self._typing_in_input():
            self.switch_tab("models")

    def action_tab_4(self) -> None:
        if not self._typing_in_input():
            self.switch_tab("logs")

    def action_tab_5(self) -> None:
        if not self._typing_in_input():
            self.switch_tab("config")

    def action_open_opencode(self) -> None:
        if self._typing_in_input():
            return
        if launch_opencode_desktop():
            self.log_activity("Launched OpenCode Desktop", "accent")
            self.notify("OpenCode Desktop launched")
        else:
            self.notify("OpenCode Desktop binary not found", severity="warning")

    def action_open_browser(self) -> None:
        if self._typing_in_input():
            return
        url = f"http://127.0.0.1:{self.port}"
        if open_browser_url(url):
            self.log_activity(f"Opened {url} in browser", "accent")
            self.notify(f"Opened {url}")
        else:
            self.notify(f"Open manually: {url}", severity="warning")

    def _do_copy(self, value: str, label: str) -> None:
        ok = copy_to_system_clipboard(value)
        try:
            self.copy_to_clipboard(value)
            ok = True
        except Exception:
            pass
        if ok:
            self.notify(f"Copied {label} to clipboard")
            self.log_activity(f"Copied {label} to clipboard", "accent")
        else:
            self.notify(f"Clipboard utility not found; value: {value}", severity="warning")

    def action_copy_key(self) -> None:
        if self._typing_in_input():
            return
        self._do_copy(self.api_key, "API key")

    def action_copy_url(self) -> None:
        if self._typing_in_input():
            return
        self._do_copy(f"http://127.0.0.1:{self.port}/v1", "endpoint URL")

    def action_reconnect_tunnel(self) -> None:
        if self._typing_in_input():
            return
        if not self.reconnecting:
            self.reconnecting = True
            self.log_activity("Reconnecting SSH tunnel...", "warn")
            self._reconnect_tunnel_worker()

    def action_toggle_idle_pause(self) -> None:
        if self._typing_in_input():
            return
        self.idle_paused = not self.idle_paused
        self.last_activity_ts = time.time()
        btn = self.query_one("#btn-pause-idle", Button)
        btn.label = "Resume Idle" if self.idle_paused else "Pause Idle"
        self.log_activity("Idle auto-shutdown paused" if self.idle_paused else "Idle auto-shutdown active", "warn" if self.idle_paused else "ok")
        self.notify("Idle auto-shutdown paused" if self.idle_paused else "Idle auto-shutdown resumed")

    def action_toggle_boot_details(self) -> None:
        if not self.is_ready:
            raw = self.query_one("#boot-raw-log", RichLog)
            raw.toggle_class("-visible")

    def action_handle_escape(self) -> None:
        if self.chat_streaming:
            self._chat_cancel = True
            self.notify("Aborted generation")
        elif self._typing_in_input():
            self.set_focus(None)

    def action_refresh_usage(self) -> None:
        self._tick_usage()
        self.notify("Refreshing Compute Units...")

    def action_clear_chat(self) -> None:
        self.chat_history.clear()
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.remove_children()
        self.notify("Chat cleared")

    def apply_theme(self, theme_name: str) -> None:
        if theme_name in THEME_NAMES:
            self.theme = theme_name
            self.settings["theme"] = theme_name
            save_settings(self.settings)
            try:
                self.query_one("#cfg-theme", Select).value = theme_name
            except Exception:
                pass
            self.log_activity(f"Theme set to {theme_name}", "accent")

    # -----------------------------------------------------------------------
    # Widget Event Handlers
    # -----------------------------------------------------------------------

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-opencode":
            self.action_open_opencode()
        elif bid == "btn-browser":
            self.action_open_browser()
        elif bid == "btn-copy-key":
            self._do_copy(self.api_key, "API key")
        elif bid == "btn-copy-url":
            self._do_copy(f"http://127.0.0.1:{self.port}/v1", "endpoint URL")
        elif bid == "btn-reveal-key":
            self.key_revealed = not self.key_revealed
            event.button.label = "Hide Key" if self.key_revealed else "Reveal Key"
            self._update_endpoint_card()
        elif bid in ("btn-reconnect", "btn-cfg-reconnect"):
            if not self.reconnecting:
                self.reconnecting = True
                self._reconnect_tunnel_worker()
        elif bid == "btn-pause-idle":
            self.idle_paused = not self.idle_paused
            self.last_activity_ts = time.time()
            event.button.label = "Resume Idle" if self.idle_paused else "Pause Idle"
        elif bid == "btn-chat-clear":
            self.action_clear_chat()
        elif bid == "btn-chat-temp":
            cycle = [0.2, 0.7, 1.0]
            try:
                nxt = cycle[(cycle.index(round(self.chat_temp, 1)) + 1) % len(cycle)]
            except ValueError:
                nxt = 0.7
            self.chat_temp = nxt
            self.settings["chat_temp"] = nxt
            save_settings(self.settings)
            event.button.label = f"Temp: {nxt:.1f}"
        elif bid == "btn-chat-think":
            self.show_thinking = not self.show_thinking
            self.settings["show_thinking"] = self.show_thinking
            save_settings(self.settings)
            event.button.label = "Thinking: On" if self.show_thinking else "Thinking: Off"
        elif bid == "btn-chat-export":
            if not self.chat_history:
                self.notify("Nothing to export yet", severity="warning")
                return
            out_path = pathlib.Path.home() / f"colab-chat-{time.strftime('%Y%m%d-%H%M%S')}.md"
            lines = [f"# {self.plan.display_name} Chat ({time.strftime('%Y-%m-%d %H:%M')})\n"]
            for m in self.chat_history:
                lines.append(f"## {m['role'].capitalize()}\n\n{m['content']}\n")
            out_path.write_text("\n".join(lines))
            self.notify(f"Saved to {out_path}")
        elif bid == "chat-send-btn":
            if self.chat_streaming:
                self._chat_cancel = True
            else:
                inp = self.query_one("#chat-input", Input)
                txt = inp.value.strip()
                if txt:
                    inp.value = ""
                    self._send_chat_message(txt)
        elif bid == "btn-swap-selected":
            self._trigger_swap_selected()
        elif bid == "btn-swap-custom":
            repo = self.query_one("#custom-repo-in", Input).value.strip()
            quant = self.query_one("#custom-quant-in", Input).value.strip()
            if not repo or not quant:
                self.notify("Enter both Hugging Face repo and quant", severity="warning")
                return
            custom = build_custom_preset(repo, quant)
            new_plan = resolve_runtime_plan("custom", self.gpu_used or "A100", custom_preset=custom)
            self._hotswap_worker(new_plan)
        elif bid == "btn-log-source":
            self.log_source = "tunnel" if self.log_source == "llama" else "llama"
            event.button.label = "Source: ssh-tunnel" if self.log_source == "tunnel" else "Source: llama-server"
            self.query_one("#card-logs").border_title = "ssh-tunnel.log" if self.log_source == "tunnel" else "llama-server.log"
            self._last_log_lines = []
        elif bid == "btn-log-follow":
            self.log_follow = not self.log_follow
            event.button.label = "Follow: On" if self.log_follow else "Follow: Paused"
        elif bid == "btn-log-copy":
            self._do_copy("\n".join(self._last_log_lines[-100:]), "recent logs")
        elif bid == "btn-refresh-cu":
            self.action_refresh_usage()
        elif bid == "btn-cfg-quit":
            self._begin_shutdown()

    def _trigger_swap_selected(self) -> None:
        if self.is_hotswapping:
            self.notify("Hot-swap already in progress", severity="warning")
            return
        table = self.query_one("#models-table", DataTable)
        if table.row_count == 0:
            return
        row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        if row_key not in MODELS:
            return
        new_plan = resolve_runtime_plan(str(row_key), self.gpu_used or "A100")
        self._hotswap_worker(new_plan)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "models-table":
            self._trigger_swap_selected()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "chat-input":
            txt = event.value.strip()
            if txt and not self.chat_streaming:
                event.input.value = ""
                self._send_chat_message(txt)
        elif event.input.id == "cfg-sysprompt":
            self.settings["system_prompt"] = event.value.strip()
            save_settings(self.settings)
            self.notify("System prompt saved")

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "log-filter-in":
            self.log_filter = event.value
            self._last_log_lines = []

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "cfg-theme" and isinstance(event.value, str):
            self.apply_theme(event.value)
        elif event.select.id == "cfg-idle" and isinstance(event.value, str):
            self.settings["idle_minutes"] = int(event.value)
            save_settings(self.settings)
            self.last_activity_ts = time.time()
            self.notify("Idle auto-shutdown updated")
        elif event.select.id == "chat-temp-select" and isinstance(event.value, str):
            self.chat_temp = float(event.value)
            self.settings["chat_temp"] = self.chat_temp
            save_settings(self.settings)

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id == "cfg-auto-open":
            self.settings["auto_open_opencode"] = bool(event.value)
            save_settings(self.settings)

    # -----------------------------------------------------------------------
    # Clean Shutdown Modal & Receipt
    # -----------------------------------------------------------------------

    def action_quit_key(self) -> None:
        if self._typing_in_input():
            return
        self._begin_shutdown()

    def action_force_quit(self) -> None:
        self._begin_shutdown()

    def _begin_shutdown(self) -> None:
        if self.is_shutting_down:
            return
        self.is_shutting_down = True
        modal = ShutdownModal()
        self.push_screen(modal)
        self._shutdown_worker(modal)

    @work(thread=True, exclusive=True, group="shutdown")
    def _shutdown_worker(self, modal: ShutdownModal) -> None:
        end_usage = self.usage
        stopped = False
        if self.demo:
            self.call_from_thread(modal.set_step, "Closing demo session...")
            time.sleep(0.25)
            end_usage = UsageInfo(balance=self.usage.balance, rate_per_hr=0.0, active_assignments=0)
        elif self.allocated:
            end_usage = teardown_all(on_step=lambda s: self.call_from_thread(modal.set_step, s))
            stopped = True
        else:
            self.call_from_thread(modal.set_step, "Closing SSH tunnel...")
            kill_existing_tunnel()

        receipt = SessionReceipt(
            duration_s=time.time() - self.start_ts,
            gpu=self.gpu_used or "none",
            model=self.plan.alias,
            quant=self.plan.quant,
            tokens_generated=self.total_gen_tok,
            prompt_tokens=self.total_prm_tok,
            peak_tps=self.peak_gen_tps,
            start_balance=self.start_balance,
            end_balance=end_usage.balance,
            active_assignments=end_usage.active_assignments,
            stopped_vm=stopped,
        )
        self.call_from_thread(self.exit, receipt)


def print_receipt(receipt: SessionReceipt | None) -> None:
    """Print a crisp post-exit confirmation receipt to stdout."""
    if receipt is None:
        return
    print()
    print("─" * 64)
    print(f"  colab-llm session ended   ·   duration {fmt_duration(receipt.duration_s)}")
    print("─" * 64)
    print(f"  GPU / Model : {receipt.gpu}  ·  {receipt.model} ({receipt.quant})")
    print(f"  Throughput  : peak {receipt.peak_tps:.1f} tok/s  ·  {receipt.tokens_generated:,} gen / {receipt.prompt_tokens:,} prompt tok")
    if receipt.end_balance is not None:
        burned = (
            f"  (burned {max(0.0, receipt.start_balance - receipt.end_balance):.2f} CU)"
            if receipt.start_balance is not None
            else ""
        )
        print(f"  Compute     : {receipt.end_balance:.2f} CU remaining{burned}")
    status_line = (
        f"✓ {receipt.active_assignments} active Colab assignments"
        if receipt.active_assignments == 0
        else f"▲ {receipt.active_assignments} active Colab assignments (run `colab-llm down`)"
    )
    print(f"  Runtime     : {status_line}")
    print("─" * 64)
