"""Compatibility entry point; the desktop and source app share one archive reader."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps' / 'engine'))
from photorecipelab.sample_archive import RemoteZip
