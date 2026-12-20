"""Artisanal btop/nvtop/Posting-inspired Textual widgets: 2D Braille graphs, precision gauges, chrome."""

from __future__ import annotations

from collections import deque

from rich.text import Text
from textual.containers import Horizontal
from textual.message import Message
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Static

# Official Unicode Braille dot bitmask (2 cols x 4 rows per character cell)
_BRAILLE_BITS = (
    (0x01, 0x08),  # row 0 (top)
    (0x02, 0x10),  # row 1
    (0x04, 0x20),  # row 2
    (0x40, 0x80),  # row 3 (bottom)
)

_EIGHTH_BLOCKS = ("", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█")


def fmt_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}"


def fmt_mmss(seconds: float) -> str:
    s = max(0, int(seconds))
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


class BrailleGraph(Widget):
    """High-resolution 2D multi-row Unicode Braille area graph (2x4 subpixels per cell)."""

    DEFAULT_CSS = """
    BrailleGraph {
        width: 1fr;
        height: 5;
        min-height: 3;
    }
    """

    def __init__(
        self,
        *,
        unit: str = "",
        fixed_max: float | None = None,
        min_ceil: float = 10.0,
        palette: str = "speed",
        max_points: int = 240,
        id: str | None = None,
        classes: str | None = None,
    ) -> None:
        super().__init__(id=id, classes=classes)
        self.unit = unit
        self.fixed_max = fixed_max
        self.min_ceil = min_ceil
        self.palette = palette  # "speed" | "thermal"
        self._data: deque[float] = deque(maxlen=max_points)

    def push(self, value: float) -> None:
        self._data.append(max(0.0, float(value)))
        self.refresh()

    def clear_data(self) -> None:
        self._data.clear()
        self.refresh()

    def _row_color(self, row: int, rows: int) -> str:
        # row 0 is top (highest value), row rows-1 is bottom (lowest)
        frac_from_bottom = 1.0 - (row / max(1, rows - 1)) if rows > 1 else 0.5
        if self.palette == "thermal":
            if frac_from_bottom >= 0.80:
                return "#f85149"
            if frac_from_bottom >= 0.55:
                return "#d29922"
            if frac_from_bottom >= 0.30:
                return "#3fb950"
            return "#2ea043"
        # "speed" palette: refined emerald -> cyan-ice gradient (zero neon purple)
        if frac_from_bottom >= 0.78:
            return "#58a6ff"
        if frac_from_bottom >= 0.45:
            return "#39c5cf"
        if frac_from_bottom >= 0.20:
            return "#3fb950"
        return "#2b7a4b"

    def render(self) -> Text:
        w = max(16, self.size.width)
        h = max(3, self.size.height)

        axis_w = 7  # e.g. "100.0 │" or "  100 │"
        plot_cols = max(8, w - axis_w)
        sub_w = plot_cols * 2
        sub_h = h * 4

        # Determine Y-axis ceiling
        if self.fixed_max is not None:
            y_max = self.fixed_max
        else:
            peak = max(self._data) if self._data else 0.0
            y_max = max(self.min_ceil, peak * 1.15)
            # Round ceiling to a clean readable step
            if y_max <= 20:
                y_max = float(int((y_max + 4) // 5) * 5)
            elif y_max <= 100:
                y_max = float(int((y_max + 9) // 10) * 10)
            else:
                y_max = float(int((y_max + 24) // 25) * 25)

        # Build right-aligned sample array of length sub_w
        vals = list(self._data)
        if len(vals) >= sub_w:
            samples = vals[-sub_w:]
        else:
            samples = [0.0] * (sub_w - len(vals)) + vals

        # Fill 2D bitmask grid: rows x plot_cols
        grid = [[0] * plot_cols for _ in range(h)]
        for x, val in enumerate(samples):
            norm = max(0.0, min(1.0, val / max(1e-6, y_max)))
            # Number of lit vertical subpixels from bottom (0..sub_h)
            lit = int(round(norm * sub_h))
            if val > 0.0 and lit == 0:
                lit = 1
            col = x // 2
            sub_c = x % 2
            for level in range(lit):
                # level 0 is very bottom subpixel -> y_px = sub_h - 1
                y_px = (sub_h - 1) - level
                row = y_px // 4
                sub_r = y_px % 4
                grid[row][col] |= _BRAILLE_BITS[sub_r][sub_c]

        out = Text()
        mid_row = h // 2
        for r in range(h):
            # Clean Y-axis ticks on top, middle, bottom rows
            if r == 0:
                lbl = f"{y_max:5.0f}" if y_max >= 10 else f"{y_max:5.1f}"
            elif r == h - 1:
                lbl = f"{0:5d}"
            elif r == mid_row and h >= 4:
                mid_v = y_max / 2.0
                lbl = f"{mid_v:5.0f}" if y_max >= 10 else f"{mid_v:5.1f}"
            else:
                lbl = "     "

            out.append(lbl + " ", style="#6e7681")
            out.append("│", style="#262d3d")

            row_style = self._row_color(r, h)
            chars = []
            for c in range(plot_cols):
                bits = grid[r][c]
                if bits:
                    chars.append(chr(0x2800 + bits))
                elif r == h - 1:
                    chars.append("⡀")  # ultra-subtle baseline dot
                else:
                    chars.append("⠀")
            line_str = "".join(chars)
            if r == h - 1:
                # Render empty baseline dots dim, active data colored
                for c, bits in enumerate(grid[r]):
                    if bits:
                        out.append(chr(0x2800 + bits), style=row_style)
                    else:
                        out.append("⡀", style="#1f2533")
            else:
                out.append(line_str, style=row_style)

            if r < h - 1:
                out.append("\n")

        return out


class PrecisionGauge(Widget):
    """Sub-character eighth-block horizontal resource meter with aligned label and readout."""

    DEFAULT_CSS = """
    PrecisionGauge {
        width: 1fr;
        height: 1;
    }
    """

    pct: reactive[float] = reactive(0.0)
    right_text: reactive[str] = reactive("0.0 / 0.0")

    def __init__(
        self,
        label: str,
        *,
        label_width: int = 10,
        right_width: int = 21,
        warn_at: float = 72.0,
        crit_at: float = 90.0,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.label = label
        self.label_width = label_width
        self.right_width = right_width
        self.warn_at = warn_at
        self.crit_at = crit_at

    def set_value(self, pct: float, right_text: str) -> None:
        self.pct = max(0.0, min(100.0, float(pct)))
        self.right_text = right_text

    def render(self) -> Text:
        w = max(28, self.size.width)
        bar_w = max(8, w - self.label_width - self.right_width - 2)
        filled_exact = (self.pct / 100.0) * bar_w
        full = int(filled_exact)
        rem_eighths = int(round((filled_exact - full) * 8))
        if rem_eighths == 8:
            full += 1
            rem_eighths = 0
        full = min(bar_w, full)
        partial = _EIGHTH_BLOCKS[rem_eighths] if (full < bar_w and rem_eighths > 0) else ""
        empty = max(0, bar_w - full - (1 if partial else 0))

        if self.pct >= self.crit_at:
            color = "#f85149"
        elif self.pct >= self.warn_at:
            color = "#d29922"
        else:
            color = "#3fb950"

        out = Text()
        out.append(f"{self.label:<{self.label_width}}", style="#8b949e")
        out.append(" ")
        out.append("█" * full + partial, style=color)
        out.append("─" * empty, style="#262d3d")
        out.append(" ")
        out.append(f"{self.right_text:>{self.right_width}}", style="#e6edf3")
        return out


class TopStatusBar(Static):
    """Single-row k9s-inspired minimalist telemetry header."""

    DEFAULT_CSS = """
    TopStatusBar {
        height: 1;
        width: 100%;
        background: $footer-background;
        padding: 0 1;
    }
    """

    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        self._state: dict = {
            "status": "BOOT",
            "gpu": "...",
            "model": "...",
            "quant": "...",
            "cu_text": "-- CU",
            "idle_text": "",
            "uptime": "00:00:00",
        }

    def update_status(self, **kwargs) -> None:
        self._state.update(kwargs)
        self.refresh()

    def render(self) -> Text:
        st = self._state
        status = st["status"]
        dot_map = {
            "READY": ("●", "#3fb950", "READY"),
            "GENERATING": ("●", "#58a6ff", "GEN"),
            "BOOT": ("◌", "#d29922", "BOOT"),
            "HOTSWAP": ("◌", "#d29922", "SWAP"),
            "RECONNECT": ("◌", "#d29922", "RECONNECT"),
            "IDLE_WARN": ("▲", "#f85149", "IDLE WARN"),
            "ERROR": ("×", "#f85149", "ERROR"),
        }
        dot, color, label = dot_map.get(status, ("●", "#8b949e", status))

        left = Text()
        left.append("colab-llm", style="bold #e6edf3")
        left.append("  │  ", style="#262d3d")
        left.append(f"{dot} {label}", style=f"bold {color}")
        left.append("  │  ", style="#262d3d")
        left.append(str(st["gpu"]), style="#e6edf3")
        left.append("  │  ", style="#262d3d")
        left.append(f"{st['model']}", style="#c9d1d9")
        if st.get("quant"):
            left.append(f" ({st['quant']})", style="#6e7681")

        right = Text()
        right.append(str(st["cu_text"]), style="#8b949e")
        if st.get("idle_text"):
            right.append("  │  ", style="#262d3d")
            idle_style = "bold #f85149" if status == "IDLE_WARN" else "#6e7681"
            right.append(str(st["idle_text"]), style=idle_style)
        right.append("  │  ", style="#262d3d")
        right.append(str(st["uptime"]), style="#8b949e")

        total_w = max(40, self.size.width - 2)
        pad = max(2, total_w - len(left.plain) - len(right.plain))
        out = Text()
        out.append_text(left)
        out.append(" " * pad)
        out.append_text(right)
        return out


class TabItem(Static):
    """Single clickable tab label inside TabStrip."""

    class Selected(Message):
        def __init__(self, tab_id: str) -> None:
            self.tab_id = tab_id
            super().__init__()

    DEFAULT_CSS = """
    TabItem {
        width: auto;
        height: 1;
        padding: 0 2 0 1;
        color: $secondary;
    }
    TabItem:hover {
        color: $foreground;
    }
    TabItem.-active {
        color: $primary;
        text-style: bold;
    }
    """

    def __init__(self, tab_id: str, key_num: str, label: str) -> None:
        super().__init__(id=f"tab-{tab_id}")
        self.tab_id = tab_id
        self.key_num = key_num
        self.label_text = label

    def on_click(self) -> None:
        self.post_message(self.Selected(self.tab_id))

    def render(self) -> Text:
        active = self.has_class("-active")
        t = Text()
        if active:
            t.append("▸ ", style="bold #58a6ff")
            t.append(self.key_num, style="bold #58a6ff")
            t.append(" " + self.label_text, style="bold #e6edf3")
        else:
            t.append("  ", style="")
            t.append(self.key_num, style="#6e7681")
            t.append(" " + self.label_text, style="#8b949e")
        return t


class TabStrip(Horizontal):
    """Clean Posting-style 1-row navigation strip."""

    DEFAULT_CSS = """
    TabStrip {
        height: 2;
        width: 100%;
        background: $background;
        border-bottom: solid $border;
        padding: 0 1;
    }
    """

    TABS = (
        ("monitor", "1", "Monitor"),
        ("chat", "2", "Chat"),
        ("models", "3", "Models"),
        ("logs", "4", "Logs"),
        ("config", "5", "Config"),
    )

    def compose(self):
        for tid, key, lbl in self.TABS:
            item = TabItem(tid, key, lbl)
            if tid == "monitor":
                item.add_class("-active")
            yield item

    def set_active(self, tab_id: str) -> None:
        for tid, _, _ in self.TABS:
            w = self.query_one(f"#tab-{tid}", TabItem)
            if tid == tab_id:
                w.add_class("-active")
            else:
                w.remove_class("-active")
            w.refresh()


class KeyFooter(Static):
    """Minimalist lazygit-style single-row contextual keybind footer."""

    DEFAULT_CSS = """
    KeyFooter {
        height: 1;
        width: 100%;
        background: $footer-background;
        padding: 0 1;
    }
    """

    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        self._hints: list[tuple[str, str]] = []

    def set_hints(self, hints: list[tuple[str, str]]) -> None:
        self._hints = hints
        self.refresh()

    def render(self) -> Text:
        out = Text()
        for idx, (key, desc) in enumerate(self._hints):
            if idx > 0:
                out.append("  ·  ", style="#262d3d")
            out.append(key, style="bold #e6edf3")
            out.append(" " + desc, style="#6e7681")
        return out
