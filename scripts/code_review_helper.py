#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
code_review_helper.py — 代码审核辅助脚本

检测可用的静态分析工具，运行并收集结果，供 agent 进行深度审查。
不替代 agent 的代码理解能力，而是做机械化的 lint/安全扫描，
让 agent 专注于逻辑审查和需求核对。

用法：
    python code_review_helper.py check                    # 检测可用工具
    python code_review_helper.py run <target_dir>          # 运行所有可用工具
    python code_review_helper.py run <target_dir> --lang py  # 仅运行 Python 工具
"""

import json
import os
import subprocess
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# 工具配置：(命令, 检测是否安装的指令, 安装提示, 适用语言)
TOOLS = {
    "ruff": {
        "check_cmd": ["ruff", "--version"],
        "run_cmd": ["ruff", "check", "--output-format=json", "{target}"],
        "install": "pip install ruff",
        "langs": ["py"],
        "category": "代码规范",
    },
    "bandit": {
        "check_cmd": ["bandit", "--version"],
        "run_cmd": ["bandit", "-f", "json", "-r", "{target}"],
        "install": "pip install bandit",
        "langs": ["py"],
        "category": "安全漏洞",
    },
    "pip_audit": {
        "check_cmd": ["pip-audit", "--version"],
        "run_cmd": ["pip-audit", "-r", "{target}/requirements.txt", "-l"],
        "install": "pip install pip-audit",
        "langs": ["py"],
        "category": "依赖安全",
        "conditional": True,  # 需要 requirements.txt 存在
    },
    "semgrep": {
        "check_cmd": ["semgrep", "--version"],
        "run_cmd": ["semgrep", "--config=auto", "--json", "{target}"],
        "install": "pip install semgrep",
        "langs": ["py", "js", "ts", "java", "go"],
        "category": "多语言安全",
        "timeout": 300,  # 首次运行需拉取规则集，默认 120s 不够
    },
    "eslint": {
        "check_cmd": ["npx", "eslint", "--version"],
        "run_cmd": ["npx", "eslint", "{target}", "--format=json"],
        "install": "npm install -g eslint",
        "langs": ["js", "ts"],
        "category": "代码规范",
    },
}


def detect_language(target_dir):
    """检测目标目录的主要编程语言"""
    path = Path(target_dir)
    if not path.is_dir():
        return []
    ext_map = {
        ".py": "py", ".js": "js", ".ts": "ts",
        ".java": "java", ".go": "go", ".rs": "rust",
    }
    counts = {}
    for f in path.rglob("*"):
        if f.is_file():
            lang = ext_map.get(f.suffix)
            if lang:
                counts[lang] = counts.get(lang, 0) + 1
    return sorted(counts, key=counts.get, reverse=True)


def _run_subprocess(cmd, timeout=10):
    """跨平台 subprocess 封装，统一 UTF-8 输出避免 Windows 乱码"""
    kwargs = {"capture_output": True, "timeout": timeout,
              "encoding": "utf-8", "errors": "replace"}
    try:
        return subprocess.run(cmd, **kwargs)
    except FileNotFoundError:
        # Windows 下 .cmd 包装器（如 npx）需 shell 才能解析，兜底重试一次
        if sys.platform == "win32":
            return subprocess.run(cmd, shell=True, **kwargs)
        raise


def check_tool(name, config):
    """检测单个工具是否可用"""
    try:
        result = _run_subprocess(config["check_cmd"], timeout=10)
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def run_tool(name, config, target):
    """运行单个工具，返回 (success, output_or_error)"""
    cmd = [arg.replace("{target}", str(target)) for arg in config["run_cmd"]]
    # 条件工具检查
    if config.get("conditional"):
        req_file = Path(target) / "requirements.txt"
        if not req_file.exists():
            return None, "跳过（无 requirements.txt）"
    try:
        result = _run_subprocess(cmd, timeout=config.get("timeout", 120))
        # v1.7 契约修正：干净通过返回 ([], None)。此前"无问题"塞在 error 槽，
        # 导致 print_run 打 ⚠️ 而非 ✅，调用方也无法区分通过/失败
        if result.returncode == 0 and not result.stdout.strip():
            return [], None
        try:
            return json.loads(result.stdout), None
        except (json.JSONDecodeError, ValueError):
            return result.stdout.strip(), None
    except FileNotFoundError:
        return None, f"工具 {name} 未安装"
    except subprocess.TimeoutExpired:
        return None, f"执行超时（>{config.get('timeout', 120)}秒）"
    except Exception as e:
        return None, str(e)


def print_check(lang_filter=None):
    """打印可用工具检测"""
    langs = detect_language(".") if not lang_filter else [lang_filter]
    print("=" * 60)
    print("  代码审核工具检测")
    print("=" * 60)

    if not langs:
        print("  未检测到代码文件（当前目录）")
        print("  请 cd 到项目目录后运行: python code_review_helper.py check")
        return

    print(f"  检测到语言: {', '.join(langs)}")
    print()

    available = []
    unavailable = []
    for name, config in TOOLS.items():
        if not set(config["langs"]) & set(langs):
            continue
        ok = check_tool(name, config)
        status = "✅" if ok else "❌"
        if ok:
            available.append((name, config))
        else:
            unavailable.append((name, config))
        print(f"  {status} {name:<12} [{config['category']}]  {'' if ok else config['install']}")

    print()
    if available:
        print(f"  🔧 可用工具: {', '.join(n for n, _ in available)}")
    if unavailable:
        print(f"  📦 建议安装: {', '.join(n for n, _ in unavailable)}")

    # agent 审查能力说明
    print()
    print("  ── 审核能力说明 ──")
    print("  即使没有工具，AI agent 仍可以进行人工代码审查：")
    print("  • 硬编码密钥/密码/Token 检测")
    print("  • SQL 注入 / XSS / 命令注入模式识别")
    print("  • 输入校验缺失检查")
    print("  • 权限控制审查")
    print("  • 与需求文档的一致性核对")
    print("  • 代码结构与命名规范")
    print()
    print("  安装一个工具即可显著提升审核效率：pip install ruff bandit")
    print()
    print("  运行审核: python code_review_helper.py run <target_dir>")


def print_run(target, lang_filter=None):
    """运行所有可用工具"""
    target_path = Path(target)
    if not target_path.is_dir():
        print(f"目录不存在: {target}")
        sys.exit(1)

    langs = detect_language(target) if not lang_filter else [lang_filter]
    print(f"审核目录: {target}")
    print(f"检测语言: {', '.join(langs)}")
    print()

    total_issues = 0
    for name, config in TOOLS.items():
        if not set(config["langs"]) & set(langs):
            continue
        if not check_tool(name, config):
            print(f"⏭️  {name}: 未安装，跳过（安装: {config['install']}）")
            continue

        print(f"🔍 {name} [{config['category']}]...", end=" ", flush=True)
        result, error = run_tool(name, config, target)
        if error:
            print(f"⚠️ {error}")
        elif isinstance(result, list):
            count = len(result)
            total_issues += count
            print(f"{'✅ 无问题' if count == 0 else f'❌ {count} 个问题'}")
        elif isinstance(result, str) and result:
            # 非 JSON 输出（如 pip-audit），估算行数
            count = result.count("\n")
            total_issues += count
            print(f"⚠️ {count} 行输出")
        else:
            print("✅ 无问题")

    print()
    print(f"总结: 发现 {total_issues} 个潜在问题（工具层面）")
    print("请将输出提供给 AI agent 进行深度审查和需求一致性核对。")


def _extract_lang(rest):
    """解析 --lang=py 与 --lang py 两种形式。

    v1.7 修复：帮助文本示例是空格形式，但旧解析只认 --lang=，空格形式被静默忽略。
    """
    for i, arg in enumerate(rest):
        if arg.startswith("--lang="):
            return arg.split("=", 1)[1]
        if arg == "--lang" and i + 1 < len(rest):
            return rest[i + 1]
    return None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法:")
        print("  python code_review_helper.py check              # 检测可用工具")
        print("  python code_review_helper.py run <target_dir>   # 运行审核")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "check":
        print_check(_extract_lang(sys.argv[2:]))

    elif cmd == "run":
        if len(sys.argv) < 3:
            print("用法: python code_review_helper.py run <target_dir> [--lang=py]")
            sys.exit(1)
        target = sys.argv[2]
        print_run(target, _extract_lang(sys.argv[3:]))

    else:
        print(f"未知命令: {cmd}")
