"""启动依赖检查与自动安装模块（仅使用 Python 标准库）。

触发条件：
1. 首次启动（尚未生成 .deps_bootstrapped.json 或环境/requirements.txt 变化）且存在缺失依赖；
2. 任意启动或运行过程中检测到缺失核心依赖 / ModuleNotFoundError。

重试策略：
- 最多自动尝试安装 3 次（第 1 次使用默认源，第 2/3 次自动回退国内镜像源）；
- 连续失败 3 次后立即停止并给出明确错误提示，避免死循环。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

BASE_DIR = Path(__file__).resolve().parent
REQUIREMENTS_FILE = BASE_DIR / "requirements.txt"
BOOTSTRAP_STATE_FILE = BASE_DIR / ".deps_bootstrapped.json"
MAX_INSTALL_ATTEMPTS = 3

# (import 模块名, requirements 包名)
ALL_DEPENDENCY_SPECS: tuple[tuple[str, str], ...] = (
    ("requests", "requests"),
    ("bs4", "beautifulsoup4"),
    ("PIL", "Pillow"),
    ("ddddocr", "ddddocr"),
    ("pytesseract", "pytesseract"),
    ("plyer", "plyer"),
)

# 必须满足的核心模块（OCR 支持 ddddocr 或 pytesseract 二选一）
CORE_MODULES: tuple[tuple[str, str], ...] = (
    ("requests", "requests"),
    ("bs4", "beautifulsoup4"),
    ("PIL", "Pillow"),
)
OCR_MODULES: tuple[tuple[str, str], ...] = (
    ("ddddocr", "ddddocr"),
    ("pytesseract", "pytesseract"),
)

# 第 1 次走默认 pip 配置；若失败，第 2/3 次自动尝试国内常用镜像源
PIP_INDEX_FALLBACKS: tuple[str | None, ...] = (
    None,
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple/",
)


class DependencyInstallError(RuntimeError):
    """自动安装 Python 依赖达到最大重试次数后仍失败。"""


def _has_module(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def find_missing_packages(specs: Sequence[tuple[str, str]] = ALL_DEPENDENCY_SPECS) -> list[str]:
    """返回 specs 中尚未安装的包名列表。"""
    importlib.invalidate_caches()
    return [pkg for mod, pkg in specs if not _has_module(mod)]


def find_missing_core_packages() -> list[str]:
    """检查运行主流程必需的核心依赖（含至少一种 OCR 后端）。"""
    importlib.invalidate_caches()
    missing = [pkg for mod, pkg in CORE_MODULES if not _has_module(mod)]
    if not any(_has_module(mod) for mod, _ in OCR_MODULES):
        missing.append("ddddocr")
    return missing


def _load_bootstrap_state(state_path: Path = BOOTSTRAP_STATE_FILE) -> dict | None:
    if not state_path.exists():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _save_bootstrap_state(
    requirements_path: Path = REQUIREMENTS_FILE,
    state_path: Path = BOOTSTRAP_STATE_FILE,
) -> None:
    try:
        req_mtime = requirements_path.stat().st_mtime if requirements_path.exists() else 0.0
        payload = {
            "installed": True,
            "python": sys.executable,
            "requirementsMtime": req_mtime,
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        }
        state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _is_first_launch(
    requirements_path: Path = REQUIREMENTS_FILE,
    state_path: Path = BOOTSTRAP_STATE_FILE,
) -> bool:
    state = _load_bootstrap_state(state_path)
    if not state or not state.get("installed"):
        return True
    if state.get("python") != sys.executable:
        return True
    if requirements_path.exists():
        try:
            if float(state.get("requirementsMtime", 0.0)) != requirements_path.stat().st_mtime:
                return True
        except (OSError, TypeError, ValueError):
            return True
    return False


def _emit(message: str, *, silent: bool = False, is_error: bool = False) -> None:
    if is_error:
        logging.error("%s", message)
    else:
        logging.info("%s", message)
    if not silent:
        stream = sys.stderr if is_error else sys.stdout
        try:
            print(message, file=stream, flush=True)
        except OSError:
            pass


def install_requirements_with_retries(
    requirements_path: Path = REQUIREMENTS_FILE,
    *,
    max_attempts: int = MAX_INSTALL_ATTEMPTS,
    silent: bool = False,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    verify_fn: Callable[[], list[str]] | None = None,
) -> None:
    """使用 pip 安装 requirements.txt，最多尝试 max_attempts 次，失败即停止。"""
    if not requirements_path.exists():
        raise DependencyInstallError(f"未找到依赖清单文件：{requirements_path}")

    attempts = max(1, int(max_attempts))
    check_missing = verify_fn or find_missing_core_packages
    last_reason = "未知错误"

    for attempt in range(1, attempts + 1):
        index_url = PIP_INDEX_FALLBACKS[min(attempt - 1, len(PIP_INDEX_FALLBACKS) - 1)]
        cmd = [sys.executable, "-m", "pip", "install", "-r", str(requirements_path)]
        source_label = "默认源"
        if index_url:
            cmd.extend(["-i", index_url])
            source_label = f"镜像源 {index_url}"

        _emit(
            f"[依赖安装] 正在自动安装 Python 依赖（第 {attempt}/{attempts} 次，使用{source_label}）...",
            silent=silent,
        )

        try:
            if silent:
                proc = runner(cmd, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            else:
                proc = runner(cmd, check=False)
        except OSError as exc:
            last_reason = f"无法启动 pip 进程: {exc}"
            _emit(f"[依赖安装] 第 {attempt}/{attempts} 次失败：{last_reason}", silent=silent, is_error=True)
            continue

        if proc.returncode != 0:
            last_reason = f"pip 返回退出码 {proc.returncode}"
            _emit(f"[依赖安装] 第 {attempt}/{attempts} 次失败：{last_reason}", silent=silent, is_error=True)
            continue

        still_missing = check_missing()
        if not still_missing:
            _emit("[依赖安装] Python 依赖安装完成。", silent=silent)
            return

        last_reason = f"安装完成后仍缺少依赖: {', '.join(still_missing)}"
        _emit(f"[依赖安装] 第 {attempt}/{attempts} 次校验未通过：{last_reason}", silent=silent, is_error=True)

    raise DependencyInstallError(
        f"自动安装 Python 依赖已连续失败 {attempts} 次，已停止重试（最后一次原因：{last_reason}）。"
        f"请检查网络连接后手动执行：\"{sys.executable}\" -m pip install -r \"{requirements_path}\""
    )


def ensure_dependencies(
    *,
    requirements_path: Path = REQUIREMENTS_FILE,
    state_path: Path = BOOTSTRAP_STATE_FILE,
    max_attempts: int = MAX_INSTALL_ATTEMPTS,
    silent: bool = False,
    missing_trigger: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> bool:
    """检查并按需自动安装 Python 依赖。返回本次是否执行了安装。"""
    first_launch = _is_first_launch(requirements_path=requirements_path, state_path=state_path)
    missing_core = find_missing_core_packages()
    missing_all = find_missing_packages() if first_launch else []

    if missing_trigger:
        _emit(f"[依赖检查] 运行时检测到缺失依赖模块：{missing_trigger}，准备自动安装...", silent=silent)
        verify_target = (
            (lambda: [missing_trigger] if not _has_module(missing_trigger) else find_missing_core_packages())
        )
        install_requirements_with_retries(
            requirements_path,
            max_attempts=max_attempts,
            silent=silent,
            runner=runner,
            verify_fn=verify_target,
        )
        _save_bootstrap_state(requirements_path=requirements_path, state_path=state_path)
        return True

    if missing_core:
        _emit(
            f"[依赖检查] 检测到缺失必要依赖（{', '.join(missing_core)}），准备自动安装...",
            silent=silent,
        )
        install_requirements_with_retries(
            requirements_path,
            max_attempts=max_attempts,
            silent=silent,
            runner=runner,
            verify_fn=find_missing_core_packages,
        )
        _save_bootstrap_state(requirements_path=requirements_path, state_path=state_path)
        return True

    if first_launch:
        if missing_all:
            _emit(
                f"[依赖检查] 首次启动检测到未安装完整依赖（{', '.join(missing_all)}），准备自动安装...",
                silent=silent,
            )
            install_requirements_with_retries(
                requirements_path,
                max_attempts=max_attempts,
                silent=silent,
                runner=runner,
                verify_fn=find_missing_core_packages,
            )
            _save_bootstrap_state(requirements_path=requirements_path, state_path=state_path)
            return True

        # 首次启动但所有依赖已齐备，写入标记即可，后续启动跳过全量检查
        _save_bootstrap_state(requirements_path=requirements_path, state_path=state_path)

    return False
