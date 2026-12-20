"""Model presets, GPU capability matrix, and VRAM-aware runtime planning."""

from __future__ import annotations

from dataclasses import dataclass

# Approximate Google Colab GPU specs and typical Compute Unit burn rates
GPU_SPECS: dict[str, dict] = {
    "G4": {
        "label": "RTX PRO 6000 Blackwell",
        "vram_gb": 96.0,
        "cu_per_hr": 10.0,
        "high_mem_supported": False,
    },
    "A100": {
        "label": "NVIDIA A100",
        "vram_gb": 40.0,  # 80 GB when High-RAM is granted
        "cu_per_hr": 9.6,
        "high_mem_supported": True,
    },
    "L4": {
        "label": "NVIDIA L4",
        "vram_gb": 24.0,
        "cu_per_hr": 4.8,
        "high_mem_supported": False,
    },
    "T4": {
        "label": "Tesla T4",
        "vram_gb": 15.0,
        "cu_per_hr": 2.17,
        "high_mem_supported": True,
    },
    "H100": {
        "label": "NVIDIA H100",
        "vram_gb": 80.0,
        "cu_per_hr": 15.0,
        "high_mem_supported": False,
    },
}

MODELS: dict[str, dict] = {
    "qwen4": {
        "repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "quant": "UD-Q4_K_M",
        "l4_quant": "UD-IQ4_XS",
        "l4_expected_gb": 32.0,
        "t4_quant": "UD-IQ2_XS",
        "t4_expected_gb": 24.5,
        "alias": "qwen4-35b-a3b-abliterated",
        "display_name": "Qwen4-35B-A3B Abliterated",
        "arch": "35B MoE · 3B active",
        "ctx": 131072,
        "l4_ctx": 65536,
        "t4_ctx": 32768,
        "output": 16384,
        "temp": "0.7",
        "top_p": "0.95",
        "expected_gb": 35.2,
        "min_gpu": "T4",
        "size_hint": "~35 GB (G4/A100: UD-Q4_K_M ~90+ tok/s | L4: UD-IQ4_XS | T4: UD-IQ2_XS ~38 tok/s)",
    },
    "qwen38-27b": {
        "repo": "huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF",
        "quant": "Huihui-Qwen3.8-27B-abliterated-Q6_K_L.gguf",
        "l4_quant": "Huihui-Qwen3.8-27B-abliterated-Q4_K.gguf",
        "l4_expected_gb": 16.8,
        "alias": "qwen3.8-27b-abliterated",
        "display_name": "Qwen3.8-27B Abliterated",
        "arch": "27B Dense",
        "ctx": 65536,
        "l4_ctx": 32768,
        "output": 16384,
        "temp": "0.7",
        "top_p": "0.95",
        "expected_gb": 24.9,
        "min_gpu": "L4",
        "size_hint": "~25 GB (G4/A100: Q6_K_L | L4 24GB: Q4_K 16.8 GB)",
    },
    "glm47": {
        "repo": "mradermacher/Huihui-GLM-4.7-Flash-abliterated-GGUF",
        "quant": "Huihui-GLM-4.7-Flash-abliterated.Q6_K.gguf",
        "l4_quant": "Huihui-GLM-4.7-Flash-abliterated.Q4_K_M.gguf",
        "l4_expected_gb": 18.1,
        "alias": "glm-4.7-flash-abliterated",
        "display_name": "GLM-4.7-Flash Abliterated",
        "arch": "30B MoE",
        "ctx": 65536,
        "l4_ctx": 32768,
        "output": 16384,
        "temp": "1.0",
        "top_p": "0.95",
        "expected_gb": 24.6,
        "min_gpu": "L4",
        "size_hint": "~25 GB (G4/A100: Q6_K | L4 24GB: Q4_K_M 18.1 GB)",
    },
    "qwen38-next": {
        "repo": "huihui-ai/Huihui-Qwen3.8-Flash-Next-abliterated-v2-GGUF",
        "quant": "unsloth-UD-IQ4_XS",
        "alias": "qwen3.8-flash-next-abliterated",
        "display_name": "Qwen3.8-Flash-Next Abliterated",
        "arch": "Large MoE",
        "ctx": 65536,
        "output": 16384,
        "temp": "0.7",
        "top_p": "0.95",
        "expected_gb": 93.7,
        "min_gpu": "G4",
        "size_hint": "~94 GB (best on G4 Blackwell 96GB VRAM)",
    },
    "glm53": {
        "repo": "huihui-ai/Huihui-GLM-5.3-Flash-abliterated-GGUF",
        "quant": "UD-Q2_K_XL",
        "alias": "glm-5.3-flash-abliterated",
        "display_name": "GLM-5.3-Flash Abliterated",
        "arch": "320B MoE · 18B active",
        "ctx": 65536,
        "output": 16384,
        "temp": "1.0",
        "top_p": "0.95",
        "expected_gb": 108.7,
        "min_gpu": "G4",
        "size_hint": "~109 GB (requires G4 Blackwell 96GB + 176GB RAM)",
    },
}


@dataclass(frozen=True)
class RuntimePlan:
    model_key: str
    repo: str
    alias: str
    display_name: str
    quant: str
    ctx_size: int
    output_tokens: int
    expected_gb: float
    temp: str
    top_p: str
    kv_cache_type: str
    fit_target_mb: int
    batch_size: int
    ubatch_size: int
    auto_note: str = ""


def resolve_runtime_plan(
    model_key: str,
    gpu_used: str,
    *,
    quant_override: str | None = None,
    ctx_override: int | None = None,
    custom_preset: dict | None = None,
) -> RuntimePlan:
    """Resolve quant, context window, KV cache type, and batch sizing for a GPU."""
    preset = dict(custom_preset if custom_preset is not None else MODELS[model_key])
    gpu = (gpu_used or "A100").upper()

    quant = quant_override
    expected_gb = float(preset.get("expected_gb", 0.0))
    auto_note = ""

    if not quant:
        if gpu == "L4" and preset.get("l4_quant"):
            quant = preset["l4_quant"]
            expected_gb = float(preset.get("l4_expected_gb", expected_gb))
            auto_note = f"Auto-selected L4 24GB quant: {quant}"
        elif gpu == "T4" and preset.get("t4_quant"):
            quant = preset["t4_quant"]
            expected_gb = float(preset.get("t4_expected_gb", expected_gb))
            auto_note = f"Auto-selected T4 16GB quant: {quant}"
        else:
            quant = preset["quant"]

    ctx_size = ctx_override
    if not ctx_size:
        if gpu == "L4" and preset.get("l4_ctx"):
            ctx_size = int(preset["l4_ctx"])
        elif gpu == "T4" and preset.get("t4_ctx"):
            ctx_size = int(preset["t4_ctx"])
        else:
            ctx_size = int(preset["ctx"])

    # GPU-aware KV cache & batch tuning:
    # q8_0 is universally safe across hybrid/MoE/SWA architectures (including Qwen4 on T4/L4/A100/G4).
    kv_cache_type = "q8_0"
    if gpu in ("T4", "L4"):
        fit_target_mb = 1024 if gpu == "T4" else 1280
        batch_size = 1024 if gpu == "T4" else 2048
        ubatch_size = 256 if gpu == "T4" else 512
    else:
        fit_target_mb = 1536
        batch_size = 2048
        ubatch_size = 512

    return RuntimePlan(
        model_key=model_key,
        repo=preset["repo"],
        alias=preset["alias"],
        display_name=preset["display_name"],
        quant=quant,
        ctx_size=ctx_size,
        output_tokens=int(preset.get("output", 16384)),
        expected_gb=expected_gb,
        temp=str(preset.get("temp", "0.7")),
        top_p=str(preset.get("top_p", "0.95")),
        kv_cache_type=kv_cache_type,
        fit_target_mb=fit_target_mb,
        batch_size=batch_size,
        ubatch_size=ubatch_size,
        auto_note=auto_note,
    )


def gpu_compatibility(model_key: str, gpu_used: str) -> tuple[str, str]:
    """Return (status_code, label) for how well a preset fits the active GPU."""
    m = MODELS[model_key]
    gpu = (gpu_used or "").upper()
    if not gpu:
        return ("ok", "ready")
    if gpu in ("G4", "H100"):
        return ("ok", "optimal")
    if gpu == "A100":
        if m.get("min_gpu") == "G4":
            return ("bad", "needs G4")
        return ("ok", "optimal")
    if gpu == "L4":
        if m.get("l4_quant"):
            return ("ok", "fits L4")
        if m.get("min_gpu") == "G4":
            return ("bad", "needs G4")
        return ("warn", "tight")
    if gpu == "T4":
        if m.get("t4_quant"):
            return ("ok", "fits T4")
        return ("bad", f"needs {m.get('min_gpu', 'L4')}+")
    return ("ok", "ready")


def short_quant(quant: str) -> str:
    """Return a concise quant label for compact tables (e.g. '...-Q6_K_L.gguf' -> 'Q6_K_L')."""
    q = quant.strip()
    if q.lower().endswith(".gguf"):
        stem = q[:-5]
        for sep in (".", "-"):
            if sep in stem:
                tail = stem.rsplit(sep, 1)[-1]
                if any(ch.isdigit() for ch in tail) and len(tail) <= 14:
                    return tail
        return stem[-14:]
    return q.removeprefix("unsloth-")


def build_custom_preset(repo: str, quant: str) -> dict:
    """Create a preset dict for an arbitrary Hugging Face GGUF repo + quant."""
    clean_repo = repo.strip().removeprefix("https://huggingface.co/").strip("/")
    slug = clean_repo.split("/")[-1].lower().replace("_", "-")
    slug = "".join(ch if ch.isalnum() or ch in "-." else "-" for ch in slug).strip("-")
    return {
        "repo": clean_repo,
        "quant": quant.strip(),
        "alias": slug or "custom-colab-model",
        "display_name": clean_repo.split("/")[-1],
        "arch": "Custom GGUF",
        "ctx": 65536,
        "output": 16384,
        "temp": "0.7",
        "top_p": "0.95",
        "expected_gb": 0.0,
        "min_gpu": "T4",
        "size_hint": f"Custom: {clean_repo} ({quant})",
    }
