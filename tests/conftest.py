"""测试环境：将仓库根目录加入 sys.path，使 scripts 包可导入。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
