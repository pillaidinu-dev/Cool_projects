import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAB / "edu"))
sys.path.insert(0, str(LAB / "audit"))
