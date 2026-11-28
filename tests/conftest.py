import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MOCK_LLM_URL", "http://localhost:9000/v1")
os.environ.setdefault("SAMPLES_DIR", str(ROOT / "data" / "resumes"))
