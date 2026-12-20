# colab-llm

One-command launcher and full-screen terminal UI to run an abliterated LLM on Google Colab instead of opening browser tabs, running notebook cells manually, and dealing with Cloudflare tunnels every time.

It uses Google's `google-colab-cli` to grab the best available GPU (tries G4 Blackwell, then A100 High-RAM/Standard, then L4/T4 with an auto-sized quant), downloads prebuilt CUDA `llama.cpp` and the GGUF model in parallel, forwards the server back to `localhost:8081` over an encrypted SSH tunnel, updates `~/.config/opencode/opencode.json`, and launches OpenCode Desktop. Re-running `colab-llm` while a session is already live reconnects in ~1 second instead of rebooting.

While running, it opens a full-screen TUI with five tabs (`1`–`5`, plus `Ctrl+P` command palette):
- **Monitor** — live 2D Braille graphs for tok/s and GPU load, VRAM/RAM/CPU/disk gauges, KV cache fill, tunnel latency, quick actions, and activity feed
- **Chat** — direct zero-tool, zero-internet Markdown streaming chat inside the terminal
- **Models** — preset compatibility table + custom HF GGUF hot-swap on your active GPU without re-queuing
- **Logs** — live searchable `llama-server` and SSH tunnel logs
- **Config** — color themes (`graphite`, `tokyo-night`, `gruvbox`, `nord`, `monochrome`), idle auto-shutdown timer (default 30 min), and live Compute Unit tracking

Hitting `q` or `Ctrl+C` tears down the tunnel, stops all Colab sessions, and prints a session receipt confirming `0` active assignments.

## Setup

Needs Linux (or macOS), Python 3.10+, OpenSSH, and a Colab account with GPU compute units. OpenCode Desktop is optional.

1. Install `google-colab-cli`, `textual`, and `httpx` into the venv:

```bash
python3 -m venv ~/.local/share/colab-cli-venv
~/.local/share/colab-cli-venv/bin/pip install --upgrade pip google-colab-cli textual httpx
ln -sf ~/.local/share/colab-cli-venv/bin/colab ~/.local/bin/colab
```

2. Make `colab-llm` executable and symlink it to your PATH (keep `colab_llm_app/` next to `colab-llm`):

```bash
chmod +x colab-llm
ln -sf "$(pwd)/colab-llm" ~/.local/bin/colab-llm
```

3. Sign into Google once (stores the OAuth token in your keyring):

```bash
colab-llm auth
```

## Usage

```bash
colab-llm                         # default: qwen4 (128K ctx), full TUI, opens OpenCode, q/Ctrl+C stops VM
colab-llm -m qwen38-27b           # use a different preset
colab-llm -g A100 -q UD-Q6_K_XL   # pick a specific GPU or quant
colab-llm --fresh                 # force a brand-new Colab VM (skip 1s instant reconnect)
colab-llm --idle 45               # idle auto-shutdown minutes (0 to disable)
colab-llm --no-open               # don't launch OpenCode Desktop
colab-llm --bg                    # run headless in the background (stop with `colab-llm down`)
colab-llm --demo                  # preview the full TUI offline (0 Colab usage)
```

Run `colab-llm up --help` for the rest of the flags (`-c` for context size, `-p` for port).

Other subcommands:
- `colab-llm status` - check the tunnel, active Colab sessions, and remaining compute units
- `colab-llm down` - kill the SSH tunnel and stop all Colab sessions
- `colab-llm models` - list the built-in presets
- `colab-llm logs` - tail `/content/llama_server.log` on the VM

## Presets

| Preset | Repo | Quant | Context | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `qwen4` (default) | `SC117/Qwen4-35B-A3B-abliterated-UD-GGUF` | `UD-Q4_K_M` (~35 GB) | 128K | MoE (3B active), ~90+ tok/s on A100, auto-sizes on L4/T4 |
| `qwen38-27b` | `huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF` | `Q6_K_L` (~25 GB) | 64K | Dense 27B, ~40-60 tok/s on A100, fits L4 at Q4_K |
| `glm47` | `mradermacher/Huihui-GLM-4.7-Flash-abliterated-GGUF` | `Q6_K` (~25 GB) | 64K | GLM MoE, ~90-140 tok/s on A100, fits L4 at Q4_K_M |
| `qwen38-next` | `huihui-ai/Huihui-Qwen3.8-Flash-Next-abliterated-v2-GGUF` | `unsloth-UD-IQ4_XS` (~94 GB) | 64K | Needs G4 96 GB VRAM |
| `glm53` | `huihui-ai/Huihui-GLM-5.3-Flash-abliterated-GGUF` | `UD-Q2_K_XL` (~109 GB) | 64K | Needs G4 96 GB VRAM + High-RAM |

## Notes

- `llama-server` only binds to `127.0.0.1` on the Colab VM and gets forwarded over `colab ssh --proxy-mode`, so nothing is exposed publicly.
- OpenAI-compatible endpoint: `http://127.0.0.1:8081/v1` (generates a fresh API key each run and writes it to `provider.colab-g4` in `~/.config/opencode/opencode.json`).
- Built-in `llama.cpp` chat UI (just chat, no tools): `http://127.0.0.1:8081` (or press `2` inside the TUI for direct terminal chat).
- Remote telemetry uses a single continuous `nvidia-smi -lms 1000` background stream rather than per-poll subprocesses, keeping monitoring overhead near zero.
- When launching OpenCode Desktop, it sets `WEBKIT_DISABLE_DMABUF_RENDERER=1` and `WEBKIT_DISABLE_COMPOSITING_MODE=1` so WebKitGTK doesn't crash on VMware.
