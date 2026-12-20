# colab-llm

One-command launcher that spins up an abliterated open-weight LLM on **Google Colab** (G4 Blackwell or A100 High-RAM), connects it privately to your local machine over an encrypted SSH tunnel (no browser tabs, no public Cloudflare/ngrok URLs), auto-configures and opens **OpenCode Desktop**, displays a live hardware & throughput dashboard, and automatically terminates the Colab VM when you press `Ctrl+C`.

## What It Does

Running `colab-llm` handles the full lifecycle automatically:

1. **GPU Provisioning (`[1/5]`):** Uses Google's official [`google-colab-cli`](https://github.com/googlecolab/google-colab-cli) to request a **G4 (RTX PRO 6000 Blackwell 96 GB)** runtime and automatically falls back to **A100 High-RAM (40 GB / 80 GB)** if G4 is at capacity or downgraded.
2. **CUDA Inference Engine (`[2/5]`):** Downloads the latest prebuilt Linux CUDA 12.8 [`llama.cpp`](https://github.com/ggml-org/llama.cpp) (`llama-server`) onto the Colab VM.
3. **Fast Model Download (`[3/5]`):** Pulls the selected abliterated GGUF weights from Hugging Face with `hf_transfer` enabled while streaming live GB downloaded, percentage, and MB/s progress.
4. **VRAM Load & Telemetry (`[4/5]`):** Starts `llama-server` bound strictly to `127.0.0.1` with `--jinja` (tool calling), `--metrics`, `--flash-attn on`, quantized KV cache (`q8_0`), and `--fit on` VRAM allocation, alongside a lightweight local-only hardware stats collector.
5. **Private SSH Tunnel & OpenCode (`[5/5]`):** Opens a single encrypted OpenSSH tunnel (`127.0.0.1:8081` for the OpenAI-compatible API + `127.0.0.1:8082` for telemetry), updates `~/.config/opencode/opencode.json`, and launches **OpenCode Desktop** automatically.
6. **Live Dashboard & Auto-Shutdown:** Displays real-time **tokens/sec** (generation & prompt), active requests, KV cache %, **GPU util / VRAM / temp / power**, **CPU %**, **System RAM**, and **Disk** every 2 seconds. Pressing **`Ctrl+C`** cleanly closes the tunnel, terminates all active Colab sessions, and prints your remaining Compute Units.

---

## Requirements

- **Linux** (or macOS) with Python 3.10+ and OpenSSH (`ssh`, `ssh-keygen`)
- A **Google Colab** account with GPU compute units (e.g., Google AI Pro / Colab Pro)
- Official [`google-colab-cli`](https://github.com/googlecolab/google-colab-cli) installed on your `PATH`
- *(Optional)* [OpenCode Desktop](https://opencode.ai) for GUI agentic coding & research

---

## Installation

### 1. Install `google-colab-cli`
```bash
# With uv (recommended):
uv tool install google-colab-cli

# Or with a dedicated venv:
python3 -m venv ~/.local/share/colab-cli-venv
~/.local/share/colab-cli-venv/bin/pip install --upgrade pip google-colab-cli
ln -sf ~/.local/share/colab-cli-venv/bin/colab ~/.local/bin/colab
```

### 2. Install `colab-llm`
```bash
chmod +x colab-llm
ln -sf "$(pwd)/colab-llm" ~/.local/bin/colab-llm
```

### 3. One-Time Google Authentication
```bash
colab-llm auth
```
Open the Google OAuth URL printed in your terminal, approve access, and paste back the authorization code. Credentials are saved in your OS keyring.

---

## Usage

```bash
# Default: spin up Qwen4-35B-A3B Abliterated (128K), open OpenCode Desktop,
# show live stats dashboard, and auto-terminate Colab VM on Ctrl+C
colab-llm

# Use a different abliterated model preset
colab-llm -m qwen38-27b

# Request a specific GPU or quant override
colab-llm -g A100 -q UD-Q6_K_XL

# Don't auto-launch OpenCode Desktop (API / private chat UI only)
colab-llm --no-open

# Run detached in the background (stop later with `colab-llm down`)
colab-llm --bg
```

### Subcommands

| Command | Description |
| :--- | :--- |
| `colab-llm` / `colab-llm up` | Spin up GPU + model + private SSH tunnel, launch OpenCode, show live dashboard (`Ctrl+C` stops VM) |
| `colab-llm down` | Kill local SSH tunnel, terminate **all** active Colab sessions, and print remaining Compute Units |
| `colab-llm status` | Show local tunnel health, GPU/CPU/RAM usage, active Colab sessions, and Compute Unit balance |
| `colab-llm models` | List all built-in abliterated model presets |
| `colab-llm logs` | Tail `/content/llama_server.log` on the running Colab VM |
| `colab-llm auth` | Run one-time Google Colab CLI authentication |

### Options for `up`

| Flag | Default | Description |
| :--- | :--- | :--- |
| `-m, --model` | `qwen4` | Abliterated model preset (`qwen4`, `qwen38-27b`, `glm47`, `qwen38-next`, `glm53`) |
| `-g, --gpu` | `auto` | Target GPU: `auto` (tries `G4`, falls back to `A100`), `G4`, `A100`, `L4`, `T4` |
| `-q, --quant` | preset default | Override Hugging Face quant directory or `.gguf` filename |
| `-c, --ctx` | preset default | Override context window length |
| `-p, --port` | `8081` | Local & remote port for `llama-server` (telemetry uses `port + 1`) |
| `--no-open` | off | Skip auto-launching OpenCode Desktop |
| `--bg` | off | Detach after startup instead of showing the foreground dashboard |

---

## Built-In Model Presets

| Preset | Hugging Face Repo | Default Quant | Context | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `qwen4` *(default)* | `SC117/Qwen4-35B-A3B-abliterated-UD-GGUF` | `UD-Q4_K_M` (~35 GB) | 128K | Fast MoE (3B active), ~90+ tok/s on A100, strong tool calling |
| `qwen38-27b` | `huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF` | `Q6_K_L` (~25 GB) | 64K | High-depth dense 27B, ~40–60 tok/s on A100 |
| `glm47` | `mradermacher/Huihui-GLM-4.7-Flash-abliterated-GGUF` | `Q6_K` (~25 GB) | 64K | Fast MoE GLM alternative, ~90–140 tok/s on A100 |
| `qwen38-next` | `huihui-ai/Huihui-Qwen3.8-Flash-Next-abliterated-v2-GGUF` | `unsloth-UD-IQ4_XS` (~94 GB) | 64K | Fits in G4 Blackwell 96 GB VRAM |
| `glm53` | `huihui-ai/Huihui-GLM-5.3-Flash-abliterated-GGUF` | `UD-Q2_K_XL` (~109 GB) | 64K | Requires G4 Blackwell 96 GB VRAM + 176 GB RAM |

---

## Endpoints While Running

- **OpenAI-compatible API:** `http://127.0.0.1:8081/v1` (with auto-generated per-session Bearer API key)
- **Built-in private Chat UI:** `http://127.0.0.1:8081` (pure text chat — zero tools, zero web access)
- **OpenCode Desktop provider:** Automatically written under `provider.colab-g4` (`Colab GPU (Abliterated)`) in `~/.config/opencode/opencode.json`
