import sys
from pathlib import Path

# contrib/ holds the optional library workflow (package bookcap_contrib); its tests live here too.
_CONTRIB = str(Path(__file__).resolve().parent.parent / "contrib")
if _CONTRIB not in sys.path:
    sys.path.insert(0, _CONTRIB)
