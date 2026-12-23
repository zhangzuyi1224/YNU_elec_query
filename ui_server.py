"""本地可视化控制面板服务端（零外部 Web 框架依赖）。"""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from bootstrap import DependencyInstallError, ensure_dependencies

if __name__ == "__main__":
    try:
        ensure_dependencies(silent=False)
    except DependencyInstallError as _dep_exc:
        print(f"依赖自动安装失败: {_dep_exc}", file=sys.stderr)
        raise SystemExit(7)

import requests

from config import (
    APP_CONFIG_FILE,
    APP_VERSION,
    BASE_DIR,
    GITHUB_RELEASES_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    LOG_FILE,
    SMTP_PRESETS,
    UI_DEFAULT_PORT,
    UI_HOST,
)
from electric_query import query_dorm_options, result_to_json_dict
from email_notifier import send_test_email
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
from main import (
    check_threshold_and_alert,
    extract_numeric_value,
    get_background_daemon_status,
    get_windows_autostart_enabled,
    next_run_time,
    query_once,
    set_windows_autostart_for_auto_query,
    setup_logging,
    start_background_daemon,
    stop_background_daemon,
)
from models import AppConfig, AutoQueryConfig, Credentials, DormQueryTarget, EmailConfig
from ocr import OcrEngine
from settings import load_app_config, save_app_config, save_auto_query_config, save_email_config

WEB_DIR = BASE_DIR / "web"
_LOG_LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+\s+\[(\w+)\]\s+(.*)$")
_QUERY_RESULT_PREFIX = "QUERY_RESULT "
_SEMVER_RE = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
_VERSION_CACHE_TTL_SEC = 1800


def parse_semver(version_text: str | None) -> tuple[int, int, int] | None:
    if not version_text:
        return None
    m = _SEMVER_RE.match(str(version_text).strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def parse_query_history(log_path: Path = LOG_FILE, limit: int = 80) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    for line in lines:
        idx = line.find(_QUERY_RESULT_PREFIX)
        if idx == -1:
            continue
        raw_json = line[idx + len(_QUERY_RESULT_PREFIX) :].strip()
        try:
            item = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        numeric = extract_numeric_value(item.get("value"))
        records.append(
            {
                "campus": item.get("campus", ""),
                "building": item.get("building", ""),
                "subBuilding": item.get("subBuilding", ""),
                "floor": item.get("floor", ""),
                "room": item.get("room", ""),
                "roomId": item.get("roomId", ""),
                "value": item.get("value"),
                "numericValue": numeric,
                "unit": item.get("unit") or "度",
                "updateTime": item.get("updateTime", ""),
            }
        )
    if limit > 0:
        return records[-limit:]
    return records


def parse_log_tail(log_path: Path = LOG_FILE, limit: int = 120) -> list[dict[str, str]]:
    if not log_path.exists():
        return []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    tail = lines[-limit:] if limit > 0 else lines
    entries: list[dict[str, str]] = []
    for line in tail:
        m = _LOG_LINE_RE.match(line)
        if m:
            entries.append({"time": m.group(1), "level": m.group(2), "message": m.group(3)})
        elif line.strip():
            entries.append({"time": "", "level": "RAW", "message": line})
    return entries


def _record_matches_target(rec: dict[str, Any], target: DormQueryTarget) -> bool:
    room = str(rec.get("room", ""))
    sub = str(rec.get("subBuilding", ""))
    bld = str(rec.get("building", ""))
    floor = str(rec.get("floor", ""))
    room_match = target.room_name in room or room in target.room_name
    sub_match = target.building_keyword in sub or target.building_keyword in bld or sub == target.display_sub_building
    floor_match = not target.floor_name or target.floor_name in floor
    return room_match and sub_match and floor_match


def _default_config_fallback() -> AppConfig:
    return AppConfig(
        credentials=Credentials(username="", password=""),
        target=DormQueryTarget(
            elcsys_id="6",
            campus_name="呈贡",
            district_keyword="梓苑1",
            building_keyword="梓1A",
            floor_name="1楼",
            room_name="A101",
            display_building="梓苑一栋",
            display_sub_building="梓1A栋",
        ),
        auto_query=AutoQueryConfig(enabled=False, times=["08:00", "20:00"], warning_threshold=20.0),
        email=EmailConfig(),
    )


class AppStateManager:
    """协调电费查询、后台定时任务、配置持久化与在线宿舍列表缓存。"""

    def __init__(self, config_path: Path = APP_CONFIG_FILE, log_path: Path = LOG_FILE) -> None:
        self.config_path = config_path
        self.log_path = log_path
        self._query_lock = threading.Lock()
        self._querying = False
        self._last_error: str | None = None
        self._last_run_at: str | None = None
        self._last_alert: dict[str, Any] | None = None

        self._session_lock = threading.Lock()
        self._cached_session = None
        self._cached_session_ts: float = 0.0
        self._cached_session_key: tuple[str, str] = ("", "")

        self._version_lock = threading.Lock()
        self._version_cache: dict[str, Any] | None = None
        self._version_cache_ts: float = 0.0

        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None

    def start_scheduler(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._stop_event.clear()
        self._scheduler_thread = threading.Thread(target=self._scheduler_loop, name="ui-scheduler", daemon=True)
        self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()
        self._wakeup_event.set()

    def notify_config_changed(self) -> None:
        self._wakeup_event.set()

    def _load_partial_fallback(self) -> AppConfig:
        base = _default_config_fallback()
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return base
        if not isinstance(raw, dict):
            return base

        acc = raw.get("account") if isinstance(raw.get("account"), dict) else {}
        q = raw.get("query") if isinstance(raw.get("query"), dict) else {}
        auto = raw.get("autoQuery") if isinstance(raw.get("autoQuery"), dict) else {}
        em = raw.get("email") if isinstance(raw.get("email"), dict) else {}

        base.credentials = Credentials(
            username=str(acc.get("name", "")).strip(),
            password=str(acc.get("password", "")).strip(),
        )
        base.target = DormQueryTarget(
            elcsys_id=str(q.get("elcsysId") or base.target.elcsys_id).strip(),
            campus_name=str(q.get("campusName") or base.target.campus_name).strip(),
            district_keyword=str(q.get("districtKeyword") or base.target.district_keyword).strip(),
            building_keyword=str(q.get("buildingKeyword") or base.target.building_keyword).strip(),
            floor_name=str(q.get("floorName") or base.target.floor_name).strip(),
            room_name=str(q.get("roomName") or base.target.room_name).strip(),
            display_building=str(q.get("displayBuilding") or base.target.display_building).strip(),
            display_sub_building=str(q.get("displaySubBuilding") or base.target.display_sub_building).strip(),
        )
        if auto:
            raw_times = auto.get("times") if isinstance(auto.get("times"), list) else []
            times = [str(t).strip() for t in raw_times if str(t).strip()]
            raw_th = auto.get("warningThreshold")
            try:
                th = float(raw_th) if raw_th not in (None, "") else None
            except (TypeError, ValueError):
                th = 20.0
            base.auto_query = AutoQueryConfig(
                enabled=bool(auto.get("enabled", False)),
                times=times,
                warning_threshold=th,
            )
        if em:
            raw_rec = em.get("recipients")
            if isinstance(raw_rec, list):
                recs = [str(r).strip() for r in raw_rec if str(r).strip()]
            elif isinstance(raw_rec, str):
                recs = [r.strip() for r in re.split(r"[,;\n\r\s]+", raw_rec) if r.strip()]
            else:
                recs = []
            try:
                port = int(em.get("smtpPort", 465))
            except (TypeError, ValueError):
                port = 465
            try:
                cd = int(em.get("cooldownMinutes", 360))
            except (TypeError, ValueError):
                cd = 360
            base.email = EmailConfig(
                enabled=bool(em.get("enabled", False)),
                smtp_host=str(em.get("smtpHost", "smtp.qq.com")).strip(),
                smtp_port=port,
                use_ssl=bool(em.get("useSsl", port == 465)),
                sender=str(em.get("sender", "")).strip(),
                auth_code=str(em.get("authCode", "")).strip(),
                recipients=recs,
                notify_on_every_query=bool(em.get("notifyOnEveryQuery", False)),
                cooldown_minutes=max(0, cd),
            )
        return base

    def _safe_load_config(self) -> tuple[AppConfig, bool, str | None]:
        if not self.config_path.exists():
            return _default_config_fallback(), False, None
        try:
            return load_app_config(self.config_path), True, None
        except CredentialFormatError as exc:
            return self._load_partial_fallback(), True, str(exc)

    def ensure_daemon_synced(self) -> None:
        cfg, exists, err = self._safe_load_config()
        if exists and err is None and cfg.auto_query and cfg.auto_query.enabled and cfg.auto_query.times:
            try:
                start_background_daemon()
            except Exception as exc:
                logging.warning("自动拉起独立后台监测进程失败，将由界面进程兜底调度: %s", exc)

    def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wakeup_event.clear()
            cfg, exists, err = self._safe_load_config()
            if (
                not exists
                or err is not None
                or not cfg.auto_query
                or not cfg.auto_query.enabled
                or not cfg.auto_query.times
            ):
                self._wakeup_event.wait(timeout=30.0)
                continue

            daemon_running, _ = get_background_daemon_status()
            if daemon_running:
                # 已由独立无窗口后台进程接管定时查询，避免重复执行
                self._wakeup_event.wait(timeout=15.0)
                continue

            now = datetime.now()
            target_dt = next_run_time(cfg.auto_query.times, now)
            wait_sec = max(1.0, (target_dt - now).total_seconds())
            woken = self._wakeup_event.wait(timeout=wait_sec)
            if self._stop_event.is_set():
                break
            if woken:
                continue

            daemon_running, _ = get_background_daemon_status()
            if daemon_running:
                continue

            try:
                self.run_query(notify_desktop=True)
            except Exception as exc:
                logging.error("UI 后台定时查询失败: %s", exc)

    def get_dashboard_state(self) -> dict[str, Any]:
        cfg, exists, cfg_error = self._safe_load_config()
        history = parse_query_history(self.log_path, limit=80)

        matched_history = [rec for rec in history if _record_matches_target(rec, cfg.target)]
        latest = matched_history[-1] if matched_history else (history[-1] if history else None)
        latest_matches_current = bool(matched_history)

        auto_q = cfg.auto_query or AutoQueryConfig(enabled=False, times=[], warning_threshold=20.0)
        email = cfg.email or EmailConfig()

        next_dt_str: str | None = None
        if exists and cfg_error is None and auto_q.enabled and auto_q.times:
            next_dt_str = next_run_time(auto_q.times, datetime.now()).strftime("%Y-%m-%d %H:%M")

        daemon_running, daemon_pid = get_background_daemon_status()
        return {
            "configExists": exists,
            "configError": cfg_error,
            "config": {
                "account": {
                    "name": cfg.credentials.username,
                    "hasPassword": bool(cfg.credentials.password),
                },
                "query": {
                    "elcsysId": cfg.target.elcsys_id,
                    "campusName": cfg.target.campus_name,
                    "districtKeyword": cfg.target.district_keyword,
                    "buildingKeyword": cfg.target.building_keyword,
                    "floorName": cfg.target.floor_name,
                    "roomName": cfg.target.room_name,
                    "displayBuilding": cfg.target.display_building,
                    "displaySubBuilding": cfg.target.display_sub_building,
                },
                "autoQuery": {
                    "enabled": auto_q.enabled,
                    "times": auto_q.times,
                    "warningThreshold": auto_q.warning_threshold,
                },
                "email": {
                    "enabled": email.enabled,
                    "smtpHost": email.smtp_host,
                    "smtpPort": email.smtp_port,
                    "useSsl": email.use_ssl,
                    "sender": email.sender,
                    "hasAuthCode": bool(email.auth_code),
                    "recipients": email.recipients or [],
                    "notifyOnEveryQuery": email.notify_on_every_query,
                    "cooldownMinutes": email.cooldown_minutes,
                },
            },
            "autostart": get_windows_autostart_enabled(),
            "daemon": {
                "running": daemon_running,
                "pid": daemon_pid,
            },
            "version": {
                "currentVersion": APP_VERSION,
                "repoUrl": GITHUB_REPO_URL,
                "releasesUrl": GITHUB_RELEASES_URL,
            },
            "smtpPresets": SMTP_PRESETS,
            "latest": latest,
            "latestMatchesCurrent": latest_matches_current,
            "history": matched_history if matched_history else history[-20:],
            "allHistory": history[-30:],
            "scheduler": {
                "active": bool(exists and cfg_error is None and auto_q.enabled and auto_q.times),
                "nextRunTime": next_dt_str,
                "lastRunAt": self._last_run_at,
                "lastError": self._last_error,
                "lastAlert": self._last_alert,
                "querying": self._querying,
            },
        }

    def run_query(self, *, notify_desktop: bool = True, force_email: bool = False) -> dict[str, Any]:
        if not self._query_lock.acquire(blocking=False):
            raise QueryError("正在查询电费，请稍候完成当前请求")

        self._querying = True
        try:
            if not self.config_path.exists():
                raise CredentialFormatError("尚未保存账号与宿舍配置，请先在「宿舍与定时」中填写并保存")
            cfg = load_app_config(self.config_path)
            result = query_once(cfg, print_output=False)
            threshold = cfg.auto_query.warning_threshold if cfg.auto_query else None
            alert = check_threshold_and_alert(
                result,
                threshold,
                email_cfg=cfg.email,
                notify_desktop=notify_desktop,
                force_email=force_email,
            )
            self._last_error = None
            self._last_run_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._last_alert = alert
            return {
                "result": result_to_json_dict(result),
                "alert": alert,
                "state": self.get_dashboard_state(),
            }
        except (CredentialFormatError, AccountAuthError, CaptchaError, LoginError, QueryError) as exc:
            self._last_error = str(exc)
            raise
        except Exception as exc:
            self._last_error = str(exc)
            raise QueryError(f"查询失败: {exc}") from exc
        finally:
            self._querying = False
            self._query_lock.release()

    def save_dorm_and_schedule(self, payload: dict[str, Any]) -> dict[str, Any]:
        old_cfg, _, _ = self._safe_load_config()

        account_in = payload.get("account") or {}
        query_in = payload.get("query") or {}
        auto_in = payload.get("autoQuery") or {}

        username = str(account_in.get("name", old_cfg.credentials.username)).strip()
        raw_password = str(account_in.get("password", "")).strip()
        password = raw_password if raw_password else old_cfg.credentials.password

        if not username:
            raise CredentialFormatError("一卡通账号（学号）不能为空")
        if not password:
            raise CredentialFormatError("一卡通密码不能为空")

        def _req(key: str, label: str, fallback: str = "") -> str:
            val = str(query_in.get(key, fallback)).strip()
            if not val:
                raise CredentialFormatError(f"{label}不能为空")
            return val

        campus_name = _req("campusName", "校区名称", old_cfg.target.campus_name)
        district_keyword = _req("districtKeyword", "区域关键字", old_cfg.target.district_keyword)
        building_keyword = _req("buildingKeyword", "楼栋关键字", old_cfg.target.building_keyword)
        floor_name = _req("floorName", "楼层", old_cfg.target.floor_name)
        room_name = _req("roomName", "房间号", old_cfg.target.room_name)
        display_building = str(query_in.get("displayBuilding", "")).strip() or district_keyword
        display_sub_building = str(query_in.get("displaySubBuilding", "")).strip() or building_keyword
        elcsys_id = str(query_in.get("elcsysId", old_cfg.target.elcsys_id or "6")).strip() or "6"

        enabled = bool(auto_in.get("enabled", False))
        raw_times = auto_in.get("times") or []
        if isinstance(raw_times, str):
            raw_times = [p.strip() for p in re.split(r"[,;\s]+", raw_times) if p.strip()]
        times: list[str] = []
        seen: set[str] = set()
        for item in raw_times:
            point = str(item).strip()
            if not point:
                continue
            if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", point):
                raise CredentialFormatError(f"时间点格式错误: {point}（应为 HH:MM）")
            if point not in seen:
                seen.add(point)
                times.append(point)
        times.sort()
        if enabled and not times:
            raise CredentialFormatError("开启自动查询时，至少需要设置一个查询时间点")

        raw_threshold = auto_in.get("warningThreshold")
        if raw_threshold in (None, ""):
            warning_threshold = None
        else:
            try:
                warning_threshold = float(raw_threshold)
            except (TypeError, ValueError) as exc:
                raise CredentialFormatError("告警阈值必须是数字") from exc
            if warning_threshold < 0:
                raise CredentialFormatError("告警阈值不能为负数")

        new_cfg = AppConfig(
            credentials=Credentials(username=username, password=password),
            target=DormQueryTarget(
                elcsys_id=elcsys_id,
                campus_name=campus_name,
                district_keyword=district_keyword,
                building_keyword=building_keyword,
                floor_name=floor_name,
                room_name=room_name,
                display_building=display_building,
                display_sub_building=display_sub_building,
            ),
            auto_query=AutoQueryConfig(enabled=enabled, times=times, warning_threshold=warning_threshold),
            email=old_cfg.email or EmailConfig(),
        )
        save_app_config(self.config_path, new_cfg)

        if "autostart" in payload:
            set_windows_autostart_for_auto_query(bool(payload["autostart"]))

        with self._session_lock:
            if (username, password) != self._cached_session_key:
                self._cached_session = None

        if enabled and times:
            try:
                start_background_daemon()
            except Exception as exc:
                logging.warning("启动后台静默监测进程失败: %s", exc)
        else:
            stop_background_daemon()

        self.notify_config_changed()
        logging.info(
            "已通过控制面板更新配置: %s %s %s %s (times=%s)",
            campus_name,
            display_sub_building,
            floor_name,
            room_name,
            times,
        )
        return self.get_dashboard_state()

    def _build_email_config_from_payload(self, payload: dict[str, Any]) -> EmailConfig:
        old_cfg, _, _ = self._safe_load_config()
        old_email = old_cfg.email or EmailConfig()

        raw_recipients = payload.get("recipients", old_email.recipients or [])
        if isinstance(raw_recipients, str):
            rec_list = [r.strip() for r in re.split(r"[,;\n\r\s]+", raw_recipients) if r.strip()]
        elif isinstance(raw_recipients, list):
            rec_list = [str(r).strip() for r in raw_recipients if str(r).strip()]
        else:
            rec_list = []

        dedup_rec: list[str] = []
        seen_rec: set[str] = set()
        for r in rec_list:
            if r not in seen_rec:
                seen_rec.add(r)
                dedup_rec.append(r)

        raw_auth = str(payload.get("authCode", "")).strip()
        auth_code = raw_auth if raw_auth else old_email.auth_code

        try:
            smtp_port = int(payload.get("smtpPort", old_email.smtp_port))
        except (TypeError, ValueError) as exc:
            raise CredentialFormatError("SMTP 端口必须是整数") from exc

        try:
            cooldown_minutes = int(payload.get("cooldownMinutes", old_email.cooldown_minutes))
        except (TypeError, ValueError) as exc:
            raise CredentialFormatError("冷却时间必须是整数（分钟）") from exc
        if cooldown_minutes < 0:
            raise CredentialFormatError("冷却时间不能为负数")

        return EmailConfig(
            enabled=bool(payload.get("enabled", old_email.enabled)),
            smtp_host=str(payload.get("smtpHost", old_email.smtp_host)).strip(),
            smtp_port=smtp_port,
            use_ssl=bool(payload.get("useSsl", old_email.use_ssl)),
            sender=str(payload.get("sender", old_email.sender)).strip(),
            auth_code=auth_code,
            recipients=dedup_rec,
            notify_on_every_query=bool(payload.get("notifyOnEveryQuery", old_email.notify_on_every_query)),
            cooldown_minutes=cooldown_minutes,
        )

    def set_service_autostart(self, enabled: bool) -> tuple[str, dict[str, Any]]:
        if enabled:
            cfg, exists, err = self._safe_load_config()
            if not exists or err is not None:
                raise CredentialFormatError("请先在「宿舍与定时」中完成账号与宿舍配置并保存")
            auto_q = cfg.auto_query
            if not auto_q or not auto_q.times:
                raise CredentialFormatError("请先在「宿舍与定时」中至少添加一个查询时间点，再开启查询服务自启")
            if not auto_q.enabled:
                auto_q.enabled = True
                save_auto_query_config(self.config_path, auto_q)

            if not set_windows_autostart_for_auto_query(True):
                raise CredentialFormatError("设置开机自启失败：仅支持 Windows，且需要当前用户注册表写入权限")

            pid: int | None = None
            try:
                pid = start_background_daemon()
            except Exception as exc:
                logging.warning("开启自启时拉起后台进程失败: %s", exc)

            self.notify_config_changed()
            logging.info("已开启查询服务开机自启 (daemon pid=%s)", pid)
            msg = (
                f"已开启查询服务开机自启，后台监测运行中（PID {pid}）"
                if pid
                else "已开启查询服务开机自启，下次开机将自动静默运行"
            )
            return msg, self.get_dashboard_state()

        if not set_windows_autostart_for_auto_query(False):
            raise CredentialFormatError("关闭开机自启失败：仅支持 Windows，或无注册表写入权限")
        logging.info("已关闭查询服务开机自启")
        return "已关闭查询服务开机自启", self.get_dashboard_state()

    def save_email(self, payload: dict[str, Any]) -> dict[str, Any]:
        email_cfg = self._build_email_config_from_payload(payload)
        if not self.config_path.exists():
            old_cfg, _, _ = self._safe_load_config()
            old_cfg.email = email_cfg
            save_app_config(self.config_path, old_cfg)
        else:
            save_email_config(self.config_path, email_cfg)
        self.notify_config_changed()
        logging.info("已更新邮件提醒配置: enabled=%s, host=%s", email_cfg.enabled, email_cfg.smtp_host)
        return self.get_dashboard_state()

    def test_email(self, payload: dict[str, Any]) -> str:
        email_cfg = self._build_email_config_from_payload(payload)
        old_cfg, _, _ = self._safe_load_config()
        t = old_cfg.target
        room_label = f"{t.campus_name} {t.display_building} {t.display_sub_building} {t.floor_name} {t.room_name}"
        send_test_email(email_cfg, room_label=room_label)
        return f"测试邮件已发送至 {', '.join(email_cfg.recipients or [])}"

    def get_version_info(self, *, force_refresh: bool = False) -> dict[str, Any]:
        with self._version_lock:
            now = time.time()
            if (
                not force_refresh
                and self._version_cache is not None
                and (now - self._version_cache_ts) < _VERSION_CACHE_TTL_SEC
            ):
                return dict(self._version_cache)

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"YNU-Elec-Query/{APP_VERSION}",
        }
        latest_tag: str | None = None
        update_url = GITHUB_RELEASES_URL
        status = "unavailable"

        try:
            rel_resp = requests.get(
                f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                headers=headers,
                timeout=6,
            )
            if rel_resp.status_code == 200:
                rel_data = rel_resp.json()
                tag_name = str(rel_data.get("tag_name") or "").strip()
                if tag_name:
                    latest_tag = tag_name
                    update_url = str(rel_data.get("html_url") or f"{GITHUB_RELEASES_URL}/tag/{tag_name}")
                    status = "ok"
            elif rel_resp.status_code == 404:
                # 尚未发布正式 Release 时，回退读取仓库最新 Tag
                tag_resp = requests.get(
                    f"https://api.github.com/repos/{GITHUB_REPO}/tags",
                    params={"per_page": 10},
                    headers=headers,
                    timeout=6,
                )
                if tag_resp.status_code == 200:
                    tags = tag_resp.json()
                    if isinstance(tags, list) and tags:
                        best_tag = None
                        best_ver: tuple[int, int, int] | None = None
                        for item in tags:
                            name = str(item.get("name") or "").strip()
                            ver = parse_semver(name)
                            if ver is not None and (best_ver is None or ver > best_ver):
                                best_ver = ver
                                best_tag = name
                        latest_tag = best_tag or str(tags[0].get("name") or "").strip() or None
                        if latest_tag:
                            update_url = f"{GITHUB_RELEASES_URL}/tag/{latest_tag}"
                            status = "ok"
        except Exception as exc:
            logging.debug("检查 GitHub 最新版本失败: %s", exc)

        cur_ver = parse_semver(APP_VERSION)
        lat_ver = parse_semver(latest_tag)
        if cur_ver is not None and lat_ver is not None:
            has_update = lat_ver > cur_ver
        else:
            has_update = bool(latest_tag and latest_tag.lower() != APP_VERSION.lower())

        info: dict[str, Any] = {
            "currentVersion": APP_VERSION,
            "latestVersion": latest_tag,
            "hasUpdate": has_update,
            "status": status,
            "repoUrl": GITHUB_REPO_URL,
            "updateUrl": update_url if has_update else GITHUB_RELEASES_URL,
        }

        with self._version_lock:
            self._version_cache = info
            self._version_cache_ts = time.time()
        return dict(info)

    def fetch_dorm_options(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        old_cfg, _, _ = self._safe_load_config()
        username = str(payload.get("username", "")).strip() or old_cfg.credentials.username
        password = str(payload.get("password", "")).strip() or old_cfg.credentials.password
        elcsys_id = str(payload.get("elcsysId", "")).strip() or old_cfg.target.elcsys_id or "6"

        if not username or not password:
            raise CredentialFormatError("请先在下方填写一卡通学号和密码，再点击「在线读取宿舍列表」")

        creds = Credentials(username=username, password=password)
        level = str(payload.get("level", "")).strip()
        area_id = str(payload.get("areaId", "")).strip()
        district_id = str(payload.get("districtId", "")).strip()
        build_id = str(payload.get("buildId", "")).strip()
        floor_id = str(payload.get("floorId", "")).strip()

        with self._session_lock:
            now = time.time()
            need_login = (
                self._cached_session is None
                or (now - self._cached_session_ts) > 240
                or self._cached_session_key != (username, password)
            )
            if need_login:
                session = build_session()
                ocr_engine = OcrEngine()
                login(session, creds, ocr_engine)
                self._cached_session = session
                self._cached_session_ts = now
                self._cached_session_key = (username, password)

            try:
                return query_dorm_options(
                    self._cached_session,
                    elcsys_id,
                    level,
                    area_id=area_id,
                    district_id=district_id,
                    build_id=build_id,
                    floor_id=floor_id,
                )
            except QueryError:
                # 会话可能已过期，重新登录后重试一次
                session = build_session()
                ocr_engine = OcrEngine()
                login(session, creds, ocr_engine)
                self._cached_session = session
                self._cached_session_ts = time.time()
                self._cached_session_key = (username, password)
                return query_dorm_options(
                    self._cached_session,
                    elcsys_id,
                    level,
                    area_id=area_id,
                    district_id=district_id,
                    build_id=build_id,
                    floor_id=floor_id,
                )


def _make_handler(manager: AppStateManager):
    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logging.debug("HTTP %s - %s", self.address_string(), format % args)

        def _send_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            target = (WEB_DIR / clean).resolve()
            if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                self._send_json({"ok": False, "error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                return
            content = target.read_bytes()
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            if ctype.startswith(("text/", "application/javascript", "application/json")):
                ctype = f"{ctype}; charset=utf-8"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def _read_json_body(self) -> dict[str, Any]:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                length = 0
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError as exc:
                raise CredentialFormatError(f"请求体 JSON 格式错误: {exc}") from exc

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/state":
                self._send_json({"ok": True, **manager.get_dashboard_state()})
                return
            if path == "/api/version":
                qs = parse_qs(parsed.query)
                force = qs.get("force", ["0"])[0] in {"1", "true", "yes"}
                self._send_json({"ok": True, **manager.get_version_info(force_refresh=force)})
                return
            if path == "/api/logs":
                qs = parse_qs(parsed.query)
                try:
                    limit = int(qs.get("limit", ["120"])[0])
                except ValueError:
                    limit = 120
                limit = max(10, min(limit, 500))
                self._send_json({"ok": True, "entries": parse_log_tail(manager.log_path, limit=limit)})
                return
            if path in ("/", "/index.html"):
                self._send_static("index.html")
                return
            self._send_static(path)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                payload = self._read_json_body()
                if path == "/api/query":
                    out = manager.run_query(
                        notify_desktop=bool(payload.get("notifyDesktop", False)),
                        force_email=bool(payload.get("forceEmail", False)),
                    )
                    self._send_json({"ok": True, **out})
                    return
                if path == "/api/config/dorm":
                    state = manager.save_dorm_and_schedule(payload)
                    daemon_info = state.get("daemon") or {}
                    msg = (
                        f"配置已保存，后台静默监测已就绪（PID {daemon_info.get('pid')}），关闭网页后也会按时自动查询"
                        if daemon_info.get("running")
                        else "宿舍与定时配置已保存"
                    )
                    self._send_json({"ok": True, "message": msg, "state": state})
                    return
                if path == "/api/daemon/start":
                    cfg, exists, err = manager._safe_load_config()
                    if not exists or err or not cfg.auto_query or not cfg.auto_query.enabled or not cfg.auto_query.times:
                        raise CredentialFormatError("请先开启「启用每日自动查询」并保存至少一个时间点")
                    pid = start_background_daemon()
                    self._send_json(
                        {
                            "ok": True,
                            "message": f"后台静默监测已启动（PID {pid}），关闭网页后仍持续运行",
                            "state": manager.get_dashboard_state(),
                        }
                    )
                    return
                if path == "/api/daemon/stop":
                    stop_background_daemon()
                    self._send_json(
                        {
                            "ok": True,
                            "message": "已停止后台静默监测进程",
                            "state": manager.get_dashboard_state(),
                        }
                    )
                    return
                if path == "/api/autostart":
                    enabled = bool(payload.get("enabled", True))
                    msg, state = manager.set_service_autostart(enabled)
                    self._send_json({"ok": True, "message": msg, "state": state})
                    return
                if path == "/api/config/email":
                    state = manager.save_email(payload)
                    self._send_json({"ok": True, "message": "邮件提醒配置已保存", "state": state})
                    return
                if path == "/api/email/test":
                    msg = manager.test_email(payload)
                    self._send_json({"ok": True, "message": msg})
                    return
                if path == "/api/dorm/options":
                    options = manager.fetch_dorm_options(payload)
                    self._send_json({"ok": True, "options": options})
                    return
                self._send_json({"ok": False, "error": "未知接口"}, status=HTTPStatus.NOT_FOUND)
            except (CredentialFormatError, EmailNotifyError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except DependencyInstallError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            except (AccountAuthError, CaptchaError, LoginError, QueryError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_GATEWAY)
            except Exception as exc:
                logging.exception("处理请求 %s 时发生异常", path)
                self._send_json({"ok": False, "error": f"服务器内部错误: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    return DashboardHandler


def _find_available_port(host: str, preferred_port: int) -> int:
    for candidate in [preferred_port, *range(preferred_port + 1, preferred_port + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, candidate))
                return candidate
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def run_ui_server(host: str = UI_HOST, port: int = UI_DEFAULT_PORT, *, open_browser: bool = True) -> int:
    setup_logging()
    actual_port = _find_available_port(host, port)
    manager = AppStateManager()
    manager.ensure_daemon_synced()
    manager.start_scheduler()

    server = ThreadingHTTPServer((host, actual_port), _make_handler(manager))
    url = f"http://{host}:{actual_port}/"
    logging.info("可视化控制面板已启动: %s", url)
    daemon_running, daemon_pid = get_background_daemon_status()
    print(f"YNU 电费监测面板已启动：{url}")
    if daemon_running:
        print(f"独立后台静默监测运行中 (PID {daemon_pid})：关闭此窗口仅停止网页面板，定时查询会继续在后台运行。")
    else:
        print("关闭此窗口将停止网页面板；在界面中开启自动查询后，会自动拉起独立的后台静默监测进程。")
    print("按 Ctrl+C 可退出网页面板。")

    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止电费监测面板。")
    finally:
        manager.stop_scheduler()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_ui_server())
