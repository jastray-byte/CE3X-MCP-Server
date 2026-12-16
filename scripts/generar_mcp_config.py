"""Genera un archivo mcp_config.json portátil resuelto dinámicamente al entorno local actual."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def construir_mcp_config() -> dict[str, object]:
    """Construye la configuración MCP estándar resolviendo rutas relativas del plugin."""
    server_root = Path(__file__).resolve().parents[1]
    venv_py = server_root / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        venv_py = Path(sys.executable)
    return {
        "mcpServers": {
            "ce3x": {
                "command": str(venv_py),
                "args": ["-I", "-m", "ce3x_mcp.server"],
                "env": {
                    "PYTHONPATH": str(server_root / "src"),
                },
            }
        }
    }


def main() -> int:
    server_root = Path(__file__).resolve().parents[1]
    target = server_root.parent / "mcp_config.json"
    cfg = construir_mcp_config()
    target.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[OK] Escrito {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
