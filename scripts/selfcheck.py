"""运行最小可用版本的自检案例，并打印通过或失败。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    print("智慧农业文献库 · 自检")
    return pytest.main(["-q", str(ROOT / "tests"), "--tb=short", "-s", "-p", "no:cacheprovider"])


if __name__ == "__main__":
    sys.exit(main())
