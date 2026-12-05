"""Collecte des infos mémoire GPU/RAM (bouton 📊 Memory de la Config)."""

import re
import subprocess
from pathlib import Path


def _run(cmd: list, timeout: float = 3.0) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        ).stdout
    except (subprocess.SubprocessError, OSError, FileNotFoundError):
        return ""


def system_memory() -> dict:
    """RAM système (mémoire unifiée de l'iGPU Strix Halo) en MiB."""
    total = avail = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                total = int(line.split()[1]) // 1024
            elif line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) // 1024
    except OSError:
        pass
    return {"total_mb": total, "available_mb": avail}


def nvidia_info() -> list:
    """GPUs NVIDIA via nvidia-smi (vide si absent)."""
    out = _run([
        "nvidia-smi",
        "--query-gpu=index,name,memory.used,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    ])
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 5:
            try:
                gpus.append({
                    "index": parts[0],
                    "name": parts[1],
                    "used_mb": int(parts[2]),
                    "total_mb": int(parts[3]),
                    "driver": parts[4],
                })
            except ValueError:
                continue
    return gpus


def rocm_info() -> list:
    """GPUs AMD via rocm-smi (vide si absent). Parsing tolérant du JSON."""
    import json
    out = _run(["rocm-smi", "--showmeminfo", "vram", "--json"])
    if not out.strip():
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    gpus = []
    for card, info in data.items():
        if not isinstance(info, dict):
            continue
        total = used = None
        for k, v in info.items():
            kl = k.lower()
            if "total memory" in kl or "total" in kl:
                total = v
            elif "used" in kl:
                used = v
        try:
            total_mb = int(total) // (1024 * 1024) if total is not None else 0
            used_mb = int(used) // (1024 * 1024) if used is not None else 0
        except (TypeError, ValueError):
            continue
        gpus.append({
            "index": str(card),
            "name": f"AMD {card}",
            "used_mb": used_mb,
            "total_mb": total_mb,
        })
    return gpus


def radeontop_info() -> dict:
    """Instantané radeontop (iGPU AMD) : GPU %, VRAM et GTT utilisés."""
    out = _run(["radeontop", "-d", "-", "-l", "1"], timeout=5.0)
    for line in out.splitlines():
        if "vram" in line.lower() and "gtt" in line.lower():
            def val(pattern):
                m = re.search(pattern, line, re.IGNORECASE)
                return float(m.group(1)) if m else 0.0
            return {
                "gpu_pct": val(r"\bgpu\s+([\d.]+)%"),
                "vram_used_mb": val(r"vram\s+[\d.]+\s*%\s*([\d.]+)\s*mb"),
                "gtt_used_mb": val(r"gtt\s+[\d.]+\s*%\s*([\d.]+)\s*mb"),
            }
    return {}


def collect() -> dict:
    """Agrège toutes les sources disponibles."""
    return {
        "system": system_memory(),
        "nvidia": nvidia_info(),
        "rocm": rocm_info(),
        "radeontop": radeontop_info(),
    }


def _gib(mb) -> str:
    try:
        mb = float(mb)
    except (TypeError, ValueError):
        return "—"
    if mb <= 0:
        return "—"
    return f"{mb / 1024:.1f} GiB"


def format_text(data: dict) -> str:
    """Texte lisible pour la fenêtre Memory."""
    lines = []

    sysm = data.get("system", {})
    lines.append("🖥️  RAM système (mémoire unifiée — ce que l'iGPU peut utiliser)")
    lines.append(f"    Total       : {_gib(sysm.get('total_mb'))}")
    lines.append(f"    Disponible  : {_gib(sysm.get('available_mb'))}")
    lines.append("")

    nv = data.get("nvidia") or []
    if nv:
        lines.append("🎮 NVIDIA (nvidia-smi)")
        for g in nv:
            driver = f" · driver {g['driver']}" if g.get("driver") else ""
            lines.append(
                f"    [{g['index']}] {g['name']} — "
                f"{_gib(g['used_mb'])} / {_gib(g['total_mb'])} utilisés{driver}"
            )
    else:
        lines.append("🎮 NVIDIA : aucun (nvidia-smi absent — pas de carte NVIDIA)")
    lines.append("")

    rc = data.get("rocm") or []
    if rc:
        lines.append("🎮 AMD ROCm (rocm-smi)")
        for g in rc:
            lines.append(
                f"    [{g['index']}] {g['name']} — "
                f"{_gib(g['used_mb'])} / {_gib(g['total_mb'])} utilisés"
            )
    else:
        lines.append("🎮 AMD ROCm : aucun (rocm-smi absent)")
    lines.append("")

    rt = data.get("radeontop") or {}
    if rt:
        lines.append("📊 AMD iGPU (radeontop)")
        lines.append(f"    GPU  : {rt.get('gpu_pct', 0.0):.1f} %")
        lines.append(f"    VRAM : {_gib(rt.get('vram_used_mb'))} utilisés (carve dédié, petit sur Strix Halo)")
        lines.append(f"    GTT  : {_gib(rt.get('gtt_used_mb'))} utilisés (mémoire système partagée)")
    else:
        lines.append("📊 AMD iGPU : radeontop indisponible")

    lines.append("")
    lines.append("ℹ️ Sur Strix Halo, la « RAM disponible » pertinente pour l'iGPU")
    lines.append("   est la RAM système ci-dessus (le GTT de radeontop y puise).")

    return "\n".join(lines)
