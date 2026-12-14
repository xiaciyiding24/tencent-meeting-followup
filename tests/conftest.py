# -*- coding: utf-8 -*-
"""pytest 配置：
1. 禁用 .pyc 生成
2. 把 scripts/ 加入 sys.path
3. session 结束自动清理 .pyc / __pycache__ / .pytest_cache
"""
import os
import shutil
import sys
from pathlib import Path

# 禁用 .pyc
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

# sys.path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))


def pytest_sessionfinish(session, exitstatus):
    """测试 session 结束自动清理"""
    project_root = Path(__file__).resolve().parent.parent
    for pyc in project_root.rglob("*.pyc"):
        try:
            pyc.unlink()
        except OSError:
            pass
    for cache_dir in sorted(project_root.rglob("__pycache__"), reverse=True):
        try:
            if cache_dir.is_dir() and not any(cache_dir.iterdir()):
                cache_dir.rmdir()
        except OSError:
            pass
    for pytest_cache in project_root.rglob(".pytest_cache"):
        try:
            shutil.rmtree(pytest_cache)
        except OSError:
            pass
