"""Compatibility launcher for Image Caption Utility."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from image_caption_utility.logging_utils import install_global_exception_logging
from image_caption_utility.app import run


if __name__ == "__main__":
    install_global_exception_logging()
    run()
