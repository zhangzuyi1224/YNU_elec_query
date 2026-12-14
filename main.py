"""程序主入口：自动登录并查询电费。"""

from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from bootstrap import DependencyInstallError, ensure_dependencies

if __name__ == "__main__":
    _is_silent_cli = any(arg.strip().lower() == "--silent" for arg in sys.argv[1:])
    try:
        ensure_dependencies(silent=_is_silent_cli)
    except DependencyInstallError as _dep_exc:
        if not _is_silent_cli:
            print(f"依赖自动安装失败: {_dep_exc}", file=sys.stderr)
        raise SystemExit(7)

from config import (
    APP_CONFIG_FILE,
    DAEMON_PID_FILE,
    DEBUG_LOG_HTTP,
    LOG_FILE,
    UI_DEFAULT_PORT,
)
from electric_query import query_electric, result_to_json_dict, result_to_pretty_text
from email_notifier import send_electric_email_if_needed
from exceptions import (
    AccountAuthError,
    CaptchaError,
    CredentialFormatError,
    EmailNotifyError,
    LoginError,
    QueryError,
)
from http_client import build_session
from login import login
from models import AppConfig, AutoQueryConfig, ElectricResult
from ocr import OcrEngine
from settings import load_app_config, save_auto_query_config

try:
    from plyer import notification as plyer_notification
except Exception:
    plyer_notification = None

if sys.platform.startswith("win"):
    import winreg


AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "YNUElectricAutoQuery"
SILENT_MODE = False


def _remove_console_stream_logging() -> None:
    logger = logging.getLogger()
    logger.handlers = [
        h
        for h in logger.handlers
        if not (isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler))
    ]


def setup_logging() -> None:
    level = logging.DEBUG if DEBUG_LOG_HTTP else logging.INFO
    logger = logging.getLogger()
    logger.setLevel(level)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(level)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    file_handler = logging.FileHandler(LOG_FILE, mode="a", encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)



def _ask_start_mode() -> str:
    print("请选择操作：")
    print("1. 查询一次电费")
    print("2. 运行自动查询")
    print("3. 配置自动查询")
    print("4. 关闭开机自启")
    print("5. 打开可视化界面")
    while True:
        choice = input("请输入选项（1/2/3/4/5）: ").strip()
        if choice in {"1", "2", "3", "4", "5"}:
            return choice
        print("请输入 1、2、3、4 或 5")


def _parse_start_mode_from_argv() -> str:
    argv = {arg.strip().lower() for arg in sys.argv[1:]}
    if "--auto" in argv:
        return "auto"
    if "--once" in argv:
        return "once"
    if "--cli" in argv:
        return "cli"
    return "ui"


def _parse_ui_options_from_argv() -> tuple[int, bool]:
    port = UI_DEFAULT_PORT
    open_browser = True
    args = sys.argv[1:]
    for idx, arg in enumerate(args):
        lower = arg.strip().lower()
        if lower == "--no-browser":
            open_browser = False
        elif lower == "--port" and idx + 1 < len(args):
            try:
                port = int(args[idx + 1])
            except ValueError:
                pass
        elif lower.startswith("--port="):
            try:
                port = int(lower.split("=", 1)[1])
            except ValueError:
                pass
    return port, open_browser


def _ask_times() -> list[str]:
    while True:
        raw = input("请输入自动查询时间点（24小时制，多个用英文逗号分隔，如 08:00,12:30）: ").strip()
        items = [part.strip() for part in raw.split(",") if part.strip()]
        if not items:
            print("至少需要输入一个时间点")
            continue

        ok = True
        dedup: list[str] = []
        seen: set[str] = set()
        for item in items:
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item):
                print(f"时间点格式错误: {item}（应为 HH:MM）")
                ok = False
                break
            if item not in seen:
                seen.add(item)
                dedup.append(item)
        if not ok:
            continue
        dedup.sort()
        return dedup


def _ask_threshold() -> float:
    while True:
        raw = input("请输入告警阈值（当剩余电量低于该值时提醒，例如 20）: ").strip()
        try:
            value = float(raw)
        except ValueError:
            print("阈值必须是数字")
            continue
        if value < 0:
            print("阈值不能为负数")
            continue
        return value


def _configure_auto_query(app_cfg: AppConfig) -> AppConfig:
    times = _ask_times()
    threshold = _ask_threshold()
    auto_query = AutoQueryConfig(enabled=True, times=times, warning_threshold=threshold)
    save_auto_query_config(APP_CONFIG_FILE, auto_query)
    set_windows_autostart_for_auto_query(True)
    print("自动查询配置已写入 query_config.json")
    print("已为自动查询设置开机自启。")
    app_cfg.auto_query = auto_query
    return app_cfg


def query_once(app_cfg: AppConfig, *, print_output: bool = True, _retried_deps: bool = False) -> ElectricResult:
    try:
        session = build_session()
        ocr_engine = OcrEngine()

        login_meta = login(session, app_cfg.credentials, ocr_engine)
        logging.debug("login_meta keys: %s", list(login_meta.keys()))

        result = query_electric(session, app_cfg.target)
        json_payload = result_to_json_dict(result)
        logging.info("QUERY_RESULT %s", json.dumps(json_payload, ensure_ascii=False))
        if print_output and not SILENT_MODE:
            print(result_to_pretty_text(result))
        return result
    except ModuleNotFoundError as exc:
        if _retried_deps:
            raise
        ensure_dependencies(missing_trigger=exc.name or "ddddocr", silent=SILENT_MODE)
        return query_once(app_cfg, print_output=print_output, _retried_deps=True)


_query_once = query_once


def extract_numeric_value(text: str | None) -> float | None:
    if text is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(text))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


_extract_numeric_value = extract_numeric_value


def _send_desktop_alert(title: str, message: str) -> bool:
    if plyer_notification is not None:
        try:
            plyer_notification.notify(title=title, message=message, app_name="YNU电费查询", timeout=10)
            return True
        except Exception:
            logging.warning("系统通知发送失败，已回退到弹窗提醒")
            logging.debug("plyer 通知失败详情", exc_info=True)
    else:
        logging.warning("未检测到 plyer，已回退到弹窗提醒")

    if sys.platform.startswith("win"):
        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x1000 | 0x30)
            return True
        except Exception:
            logging.debug("Windows 弹窗通知失败", exc_info=True)

    print(f"{title}: {message}")
    return False


def check_threshold_and_alert(
    result: ElectricResult,
    threshold: float | None,
    *,
    email_cfg=None,
    notify_desktop: bool = True,
    force_email: bool = False,
) -> dict[str, object]:
    value = extract_numeric_value(result.value)
    is_low = False
    desktop_alerted = False
    email_sent = False
    email_message = "邮件提醒未开启"

    if value is None:
        logging.warning("无法解析数值，跳过阈值判断: value=%s", result.value)
    elif threshold is not None and value < threshold:
        is_low = True
        message = f"当前剩余电量 {value} 度，低于阈值 {threshold} 度，请及时充值。"
        logging.warning("低电量告警: %s", message)
        if notify_desktop:
            desktop_alerted = _send_desktop_alert("YNU 电量告警", message)

    if email_cfg is not None and email_cfg.enabled:
        try:
            email_sent, email_message = send_electric_email_if_needed(
                email_cfg,
                result,
                value,
                threshold,
                force=force_email,
            )
        except EmailNotifyError as exc:
            email_message = str(exc)
            logging.error("邮件提醒发送失败: %s", exc)
        except Exception:
            email_message = "邮件提醒发送出现未知异常"
            logging.exception("邮件提醒发送出现未处理异常")

    return {
        "numericValue": value,
        "threshold": threshold,
        "isLow": is_low,
        "desktopAlerted": desktop_alerted,
        "emailSent": email_sent,
        "emailMessage": email_message,
    }


_check_threshold_and_alert = check_threshold_and_alert


def next_run_time(time_points: list[str], now: datetime) -> datetime:
    candidates: list[datetime] = []
    for point in time_points:
        hour, minute = (int(part) for part in point.split(":"))
        candidates.append(now.replace(hour=hour, minute=minute, second=0, microsecond=0))

    today_future = [dt for dt in candidates if dt > now]
    if today_future:
        return min(today_future)

    first_today = min(candidates)
    return first_today + timedelta(days=1)


_next_run_time = next_run_time


def _set_console_visible(visible: bool) -> None:
    if not sys.platform.startswith("win"):
        return
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if not hwnd:
        return
    show_cmd = 5 if visible else 0
    ctypes.windll.user32.ShowWindow(hwnd, show_cmd)


def _enter_silent_mode() -> None:
    global SILENT_MODE
    SILENT_MODE = True

    # 后台模式避免 stdout/stderr 写入控制台导致异常。
    try:
        devnull = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = devnull
        sys.stderr = devnull
    except OSError:
        pass

    if not sys.platform.startswith("win"):
        return

    _remove_console_stream_logging()

    try:
        _set_console_visible(False)
    except Exception:
        logging.debug("隐藏控制台失败", exc_info=True)

    try:
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        logging.debug("脱离控制台失败", exc_info=True)


def _sleep_hidden(seconds: float) -> None:
    if seconds <= 0:
        return
    time.sleep(seconds)


def _get_file_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _sleep_watching_config(target_dt: datetime, config_path: Path, initial_mtime: float) -> bool:
    """等待直到 target_dt，期间每 3 秒检测配置文件是否变动。若配置变动返回 True。"""
    while True:
        remaining = (target_dt - datetime.now()).total_seconds()
        if remaining <= 0:
            return False
        _sleep_hidden(min(3.0, remaining))
        if _get_file_mtime(config_path) != initial_mtime:
            logging.info("检测到配置文件更新，重新计算定时计划")
            return True


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def get_background_daemon_status(pid_path: Path = DAEMON_PID_FILE) -> tuple[bool, int | None]:
    if not pid_path.exists():
        return False, None
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False, None
    if _is_pid_alive(pid):
        return True, pid
    try:
        pid_path.unlink(missing_ok=True)
    except OSError:
        pass
    return False, None


def stop_background_daemon(pid_path: Path = DAEMON_PID_FILE) -> bool:
    running, pid = get_background_daemon_status(pid_path)
    if not running or pid is None:
        return False
    try:
        if sys.platform.startswith("win"):
            PROCESS_TERMINATE = 0x0001
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if handle:
                try:
                    ctypes.windll.kernel32.TerminateProcess(handle, 0)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError:
        logging.debug("停止后台守护进程失败: pid=%s", pid, exc_info=True)
    try:
        pid_path.unlink(missing_ok=True)
    except OSError:
        pass
    logging.info("已停止后台静默监测进程 (PID %s)", pid)
    return True


def start_background_daemon(pid_path: Path = DAEMON_PID_FILE) -> int:
    running, pid = get_background_daemon_status(pid_path)
    if running and pid is not None:
        return pid

    script_path = str(Path(__file__).resolve())
    python_exe = sys.executable
    if sys.platform.startswith("win"):
        pythonw_exe = str(Path(python_exe).with_name("pythonw.exe"))
        if os.path.exists(pythonw_exe):
            python_exe = pythonw_exe
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        proc = subprocess.Popen(
            [python_exe, script_path, "--auto", "--silent"],
            cwd=str(Path(__file__).resolve().parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
    else:
        proc = subprocess.Popen(
            [python_exe, script_path, "--auto", "--silent"],
            cwd=str(Path(__file__).resolve().parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    try:
        pid_path.write_text(str(proc.pid), encoding="utf-8")
    except OSError:
        pass
    logging.info("已启动独立后台静默监测进程 (PID %s)", proc.pid)
    return proc.pid


def _register_daemon_pid(pid_path: Path = DAEMON_PID_FILE) -> None:
    my_pid = os.getpid()
    try:
        pid_path.write_text(str(my_pid), encoding="utf-8")
    except OSError:
        pass

    def _cleanup() -> None:
        try:
            if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(my_pid):
                pid_path.unlink(missing_ok=True)
        except OSError:
            pass

    atexit.register(_cleanup)


def get_windows_autostart_enabled() -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return bool(str(value).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_windows_autostart_for_auto_query(enabled: bool) -> bool:
    if not sys.platform.startswith("win"):
        return False

    script_path = str(Path(__file__).resolve())
    python_exe = sys.executable
    pythonw_exe = str(Path(python_exe).with_name("pythonw.exe"))
    if os.path.exists(pythonw_exe):
        python_exe = pythonw_exe
    command = f'"{python_exe}" "{script_path}" --auto --silent'

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        logging.exception("设置开机自启失败")
        return False


_set_windows_autostart_for_auto_query = set_windows_autostart_for_auto_query


def _disable_autostart() -> None:
    if not sys.platform.startswith("win"):
        print("当前系统非 Windows，未设置开机自启。")
        return
    set_windows_autostart_for_auto_query(False)
    print("已关闭开机自启。")


def _run_scheduled_mode(app_cfg: AppConfig) -> int:
    assert app_cfg.auto_query is not None
    if not app_cfg.auto_query.times:
        raise CredentialFormatError("自动查询已开启，但未配置时间点")

    running, existing_pid = get_background_daemon_status()
    if running and existing_pid is not None and existing_pid != os.getpid():
        logging.info("检测到已有后台监测进程在运行 (PID %s)，当前重复实例 (PID %s) 自动退出", existing_pid, os.getpid())
        return 0

    _register_daemon_pid()
    logging.info("后台定时监测已启动 (PID %s)，时间点: %s", os.getpid(), ", ".join(app_cfg.auto_query.times))
    logging.info("告警阈值: %s", app_cfg.auto_query.warning_threshold)

    while True:
        mtime = _get_file_mtime(APP_CONFIG_FILE)
        try:
            app_cfg = load_app_config(APP_CONFIG_FILE)
        except Exception as exc:
            logging.warning("重载配置文件失败，继续沿用当前配置: %s", exc)

        if not app_cfg.auto_query or not app_cfg.auto_query.enabled or not app_cfg.auto_query.times:
            logging.info("自动查询在配置中已关闭，暂停等待配置变更")
            _sleep_watching_config(datetime.now() + timedelta(seconds=60), APP_CONFIG_FILE, mtime)
            continue

        now = datetime.now()
        next_time = next_run_time(app_cfg.auto_query.times, now)
        logging.info("下一次自动查询时间: %s", next_time.strftime("%Y-%m-%d %H:%M:%S"))
        changed = _sleep_watching_config(next_time, APP_CONFIG_FILE, mtime)
        if changed:
            continue

        try:
            app_cfg = load_app_config(APP_CONFIG_FILE)
            if not app_cfg.auto_query or not app_cfg.auto_query.enabled:
                continue
            logging.info("开始执行定时自动查询...")
            result = query_once(app_cfg)
            threshold = app_cfg.auto_query.warning_threshold if app_cfg.auto_query else None
            check_threshold_and_alert(result, threshold, email_cfg=app_cfg.email)
        except DependencyInstallError as exc:
            logging.error("自动安装缺失依赖失败，已停止本次定时查询: %s", exc)
        except (AccountAuthError, CaptchaError, LoginError, QueryError) as exc:
            logging.error("自动查询失败: %s", exc)
        except Exception:
            logging.exception("自动查询出现未处理异常")


def main() -> int:
    setup_logging()

    try:
        arg_mode = _parse_start_mode_from_argv()
        if arg_mode == "ui":
            from ui_server import run_ui_server

            port, open_browser = _parse_ui_options_from_argv()
            return run_ui_server(port=port, open_browser=open_browser)

        app_cfg = load_app_config(APP_CONFIG_FILE)
        logging.info("已读取配置文件: %s", APP_CONFIG_FILE)
        logging.info("已读取凭据，账号: ***%s", app_cfg.credentials.username[8:])

        if arg_mode == "auto":
            if not app_cfg.auto_query or not app_cfg.auto_query.enabled:
                raise CredentialFormatError("未配置自动查询，请先运行并选择“配置自动查询”")
            _enter_silent_mode()
            return _run_scheduled_mode(app_cfg)

        if arg_mode == "once":
            result = query_once(app_cfg)
            threshold = app_cfg.auto_query.warning_threshold if app_cfg.auto_query else None
            check_threshold_and_alert(result, threshold, email_cfg=app_cfg.email)
            return 0

        mode = _ask_start_mode()
        if mode == "5":
            from ui_server import run_ui_server

            port, open_browser = _parse_ui_options_from_argv()
            return run_ui_server(port=port, open_browser=open_browser)
        if mode == "2":
            if not app_cfg.auto_query or not app_cfg.auto_query.enabled:
                raise CredentialFormatError("未配置自动查询，请先选择“配置自动查询”")
            _enter_silent_mode()
            return _run_scheduled_mode(app_cfg)
        if mode == "3":
            app_cfg = _configure_auto_query(app_cfg)
            _enter_silent_mode()
            return _run_scheduled_mode(app_cfg)
        if mode == "4":
            _disable_autostart()
            return 0

        result = query_once(app_cfg)
        threshold = app_cfg.auto_query.warning_threshold if app_cfg.auto_query else None
        check_threshold_and_alert(result, threshold, email_cfg=app_cfg.email)
        return 0

    except CredentialFormatError as exc:
        print(f"凭据读取失败: {exc}", file=sys.stderr)
        return 2
    except AccountAuthError as exc:
        print(f"登录失败（账号密码问题）: {exc}", file=sys.stderr)
        return 3
    except CaptchaError as exc:
        print(f"登录失败（验证码问题）: {exc}", file=sys.stderr)
        return 4
    except LoginError as exc:
        print(f"登录失败: {exc}", file=sys.stderr)
        return 5
    except DependencyInstallError as exc:
        print(f"依赖自动安装失败: {exc}", file=sys.stderr)
        return 7
    except ModuleNotFoundError as exc:
        try:
            ensure_dependencies(missing_trigger=exc.name, silent=SILENT_MODE)
            print("已自动补装缺失依赖，请重新运行程序。", file=sys.stderr)
            return 0
        except DependencyInstallError as dep_exc:
            print(f"依赖自动安装失败: {dep_exc}", file=sys.stderr)
            return 7
    except QueryError as exc:
        print(f"电费查询失败: {exc}", file=sys.stderr)
        return 6
    except Exception as exc:
        print(f"未处理异常: {exc}", file=sys.stderr)
        logging.debug("Unhandled exception details:\n%s", traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
