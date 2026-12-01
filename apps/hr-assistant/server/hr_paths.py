"""Local workspace roots for separately provisioned HR source assets."""
import os
from pathlib import Path, PureWindowsPath
import re

APP_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = Path(os.environ.get('KLINK_HR_WORKSPACE') or APP_ROOT.parent).expanduser().resolve()


def original_source_path(recorded_path: str, expected_hash: str) -> Path:
    """Locate a pinned original in a portable bundle when one is configured."""
    configured = os.getenv('KLINK_HR_ORIGINALS_DIR')
    if not configured:
        return Path(recorded_path)
    if not re.fullmatch(r'[a-f0-9]{64}', expected_hash):
        raise ValueError('Invalid source artifact digest')
    suffix = PureWindowsPath(recorded_path).suffix.lower()
    if suffix and not re.fullmatch(r'\.[a-z0-9]{1,12}', suffix):
        raise ValueError('Invalid source artifact extension')
    directory = Path(configured).expanduser().resolve()
    candidate = (directory/(expected_hash+suffix)).resolve()
    if not candidate.is_relative_to(directory):
        raise ValueError('Source artifact is outside the configured directory')
    return candidate
