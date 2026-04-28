"""Write reports and generated docs to files."""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def write_report(content: str, output_path: str | Path) -> Path:
    """Write markdown content to a file, creating parent directories as needed."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    logger.info("Wrote report to %s", path)
    return path
