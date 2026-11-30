"""Local workspace roots for separately provisioned HR source assets."""
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = Path(os.environ.get('KLINK_HR_WORKSPACE') or APP_ROOT.parent).expanduser().resolve()
