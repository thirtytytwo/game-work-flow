"""Windows GUI entry point. Drop a supported asset onto the executable to import it."""
from pathlib import Path
import sys

from vfxbridge.studio.window import launch


if __name__ == "__main__":
    sys.exit(launch(Path(sys.argv[1]) if len(sys.argv) > 1 else None))
