"""Restrained, utilitarian dark terminal themes inspired by btop, Posting, and Ghostty."""

from __future__ import annotations

from textual.theme import Theme

THEMES: list[Theme] = [
    Theme(
        name="graphite",
        primary="#58a6ff",      # crisp ice-blue focus
        secondary="#8b949e",    # steel secondary
        accent="#39c5cf",       # restrained cyan data accent
        foreground="#e6edf3",   # clean bone-white text
        background="#0d1016",   # deep matte obsidian
        surface="#131720",      # elevated panel
        panel="#191e2a",        # interactive control surface
        success="#3fb950",      # emerald healthy/speed
        warning="#d29922",      # amber warm/caution
        error="#f85149",        # coral critical
        dark=True,
        variables={
            "border": "#262d3d",
            "border-blurred": "#1f2533",
            "scrollbar": "#2d3548",
            "scrollbar-hover": "#44506b",
            "footer-background": "#0a0d12",
        },
    ),
    Theme(
        name="tokyo-night",
        primary="#7aa2f7",
        secondary="#787c99",
        accent="#7dcfff",
        foreground="#c0caf5",
        background="#16161e",
        surface="#1a1b26",
        panel="#24283b",
        success="#9ece6a",
        warning="#e0af68",
        error="#f7768e",
        dark=True,
        variables={
            "border": "#292e42",
            "border-blurred": "#222638",
            "scrollbar": "#3b4261",
            "scrollbar-hover": "#545c7e",
            "footer-background": "#13131a",
        },
    ),
    Theme(
        name="gruvbox",
        primary="#83a598",
        secondary="#a89984",
        accent="#fabd2f",
        foreground="#ebdbb2",
        background="#1d2021",
        surface="#282828",
        panel="#32302f",
        success="#b8bb26",
        warning="#fe8019",
        error="#fb4934",
        dark=True,
        variables={
            "border": "#3c3836",
            "border-blurred": "#32302f",
            "scrollbar": "#504945",
            "scrollbar-hover": "#665c54",
            "footer-background": "#17191a",
        },
    ),
    Theme(
        name="nord",
        primary="#88c0d0",
        secondary="#81a1c1",
        accent="#8fbcbb",
        foreground="#eceff4",
        background="#242933",
        surface="#2e3440",
        panel="#3b4252",
        success="#a3be8c",
        warning="#ebcb8b",
        error="#bf616a",
        dark=True,
        variables={
            "border": "#434c5e",
            "border-blurred": "#3b4252",
            "scrollbar": "#4c566a",
            "scrollbar-hover": "#5e6a82",
            "footer-background": "#1f242d",
        },
    ),
    Theme(
        name="monochrome",
        primary="#e6e6e6",
        secondary="#8a8a8a",
        accent="#c4c4c4",
        foreground="#e6e6e6",
        background="#0a0a0a",
        surface="#111111",
        panel="#1a1a1a",
        success="#4ade80",
        warning="#fbbf24",
        error="#f87171",
        dark=True,
        variables={
            "border": "#2a2a2a",
            "border-blurred": "#1f1f1f",
            "scrollbar": "#333333",
            "scrollbar-hover": "#525252",
            "footer-background": "#070707",
        },
    ),
]

THEME_NAMES: list[str] = [t.name for t in THEMES]
