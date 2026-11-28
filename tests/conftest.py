import os
import tempfile
from pathlib import Path

os.environ.setdefault("DROP_ROUTE_DB", str(Path(tempfile.mkdtemp()) / "test.db"))
