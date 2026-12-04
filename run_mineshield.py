"""
One-Command Launcher for MineShield Stage 2 (`run_mineshield.py`)
=================================================================
Usage:
    e:\\mining\\.venv\\Scripts\\python.exe e:\\mining\\run_mineshield.py
Opens:
    http://127.0.0.1:8080
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parent
GATEWAY_DIR = ROOT_DIR / "gateway-59"
for _p in (str(ROOT_DIR), str(GATEWAY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def main() -> None:
    host = os.environ.get("MINESHIELD_HOST", "127.0.0.1")
    port = int(os.environ.get("MINESHIELD_PORT", "8080"))
    print("=" * 72)
    print(" 险峰-矿盾 MineShield V2.0 — 采动边坡智能预警与双规联网工作台")
    print(f" 浏览器访问地址: http://{host}:{port}")
    print(" 支持 100% 煤矿断网内网零外链秒开 | 按 Ctrl+C 安全退出")
    print("=" * 72)
    from app import app  # noqa: E402

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
