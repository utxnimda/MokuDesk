"""Host worker composition for runtime diagnostics and shared AI settings."""
from pathlib import Path
import sys

if not getattr(sys, "frozen", False):
    project_root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(project_root))
    sys.path.insert(0, str(project_root / "apps/framework/worker"))

from opendesk_worker.__main__ import main
from opendesk_worker.ai import register_ai_settings

if __name__ == "__main__":
    raise SystemExit(main(register_ai_settings))
