import sys
from pathlib import Path

# Let every test file do "import review" without its own path handling.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
