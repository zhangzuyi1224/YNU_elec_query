"""读取统一配置文件。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from exceptions import CredentialFormatError
from models import AppConfig, AutoQueryConfig, Credentials, DormQueryTarget, EmailConfig


def _must_text(obj: dict, key: str, hint: str) -> str:
    value = str(obj.get(key, "")).strip()
    if not value:
        raise CredentialFormatError(f"配置项缺失或为空: {hint}")
    return value


def _parse_time_point(value: str) -> str:
    text = str(value).strip()
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text):
        raise CredentialFormatError(f"时间点格式错误: {text}，应为 HH:MM")
    return text


def _parse_auto_query_config(data: dict) -> AutoQueryConfig | None:
    raw = data.get("autoQuery")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CredentialFormatError("配置项 autoQuery 必须是对象")

    enabled = bool(raw.get("enabled", False))
    raw_times = raw.get("times") or []
    if not isinstance(raw_times, list):
        raise CredentialFormatError("配置项 autoQuery.times 必须是数组")

    times: list[str] = []
    seen: set[str] = set()
    for item in raw_times:
        point = _parse_time_point(str(item))
        if point not in seen:
            seen.add(point)
            times.append(point)

    times.sort()

    threshold = raw.get("warningThreshold")
    if threshold in (None, ""):
        warning_threshold = None
    else:
        try:
            warning_threshold = float(threshold)
        except (TypeError, ValueError) as exc:
            raise CredentialFormatError("配置项 autoQuery.warningThreshold 必须是数字") from exc

    if enabled and not times:
        raise CredentialFormatError("autoQuery.enabled=true 时，autoQuery.times 不能为空")

    return AutoQueryConfig(enabled=enabled, times=times, warning_threshold=warning_threshold)


def _parse_recipients(raw_recipients: object) -> list[str]:
    if raw_recipients is None:
        return []
    if isinstance(raw_recipients, str):
        items = re.split(r"[,;\s]+", raw_recipients.strip())
    elif isinstance(raw_recipients, list):
        items = [str(item).strip() for item in raw_recipients]
    else:
        raise CredentialFormatError("配置项 email.recipients 必须是数组或字符串")

    dedup: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            dedup.append(item)
    return dedup


def _parse_email_config(data: dict) -> EmailConfig:
    raw = data.get("email")
    if raw is None:
        return EmailConfig()
    if not isinstance(raw, dict):
        raise CredentialFormatError("配置项 email 必须是对象")

    enabled = bool(raw.get("enabled", False))
    smtp_host = str(raw.get("smtpHost", "smtp.qq.com")).strip()
    raw_port = raw.get("smtpPort", 465)
    try:
        smtp_port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise CredentialFormatError("配置项 email.smtpPort 必须是整数") from exc
    if smtp_port <= 0 or smtp_port > 65535:
        raise CredentialFormatError("配置项 email.smtpPort 必须在 1~65535 之间")

    use_ssl = bool(raw.get("useSsl", smtp_port == 465))
    sender = str(raw.get("sender", "")).strip()
    auth_code = str(raw.get("authCode", "")).strip()
    recipients = _parse_recipients(raw.get("recipients"))
    notify_on_every_query = bool(raw.get("notifyOnEveryQuery", False))

    raw_cooldown = raw.get("cooldownMinutes", 360)
    try:
        cooldown_minutes = int(raw_cooldown)
    except (TypeError, ValueError) as exc:
        raise CredentialFormatError("配置项 email.cooldownMinutes 必须是整数") from exc
    if cooldown_minutes < 0:
        raise CredentialFormatError("配置项 email.cooldownMinutes 不能为负数")

    return EmailConfig(
        enabled=enabled,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        use_ssl=use_ssl,
        sender=sender,
        auth_code=auth_code,
        recipients=recipients,
        notify_on_every_query=notify_on_every_query,
        cooldown_minutes=cooldown_minutes,
    )


def load_app_config(path: Path) -> AppConfig:
    if not path.exists():
        raise CredentialFormatError(f"配置文件不存在: {path}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CredentialFormatError(f"配置文件不是合法 JSON: {exc}") from exc

    account = data.get("account") or {}
    query = data.get("query") or {}
    auto_query = _parse_auto_query_config(data)
    email_cfg = _parse_email_config(data)

    credentials = Credentials(
        username=_must_text(account, "name", "account.name"),
        password=_must_text(account, "password", "account.password"),
    )

    target = DormQueryTarget(
        elcsys_id=_must_text(query, "elcsysId", "query.elcsysId"),
        campus_name=_must_text(query, "campusName", "query.campusName"),
        district_keyword=_must_text(query, "districtKeyword", "query.districtKeyword"),
        building_keyword=_must_text(query, "buildingKeyword", "query.buildingKeyword"),
        floor_name=_must_text(query, "floorName", "query.floorName"),
        room_name=_must_text(query, "roomName", "query.roomName"),
        display_building=_must_text(query, "displayBuilding", "query.displayBuilding"),
        display_sub_building=_must_text(query, "displaySubBuilding", "query.displaySubBuilding"),
    )

    return AppConfig(
        credentials=credentials,
        target=target,
        auto_query=auto_query,
        email=email_cfg,
    )


def _read_raw_json(path: Path) -> dict:
    if not path.exists():
        raise CredentialFormatError(f"配置文件不存在: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CredentialFormatError(f"配置文件不是合法 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CredentialFormatError("配置文件根节点必须是 JSON 对象")
    return data


def _write_raw_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_auto_query_config(path: Path, cfg: AutoQueryConfig) -> None:
    data = _read_raw_json(path)
    data["autoQuery"] = {
        "enabled": cfg.enabled,
        "times": cfg.times,
        "warningThreshold": cfg.warning_threshold,
    }
    _write_raw_json(path, data)


def save_email_config(path: Path, cfg: EmailConfig) -> None:
    data = _read_raw_json(path)
    data["email"] = {
        "enabled": cfg.enabled,
        "smtpHost": cfg.smtp_host,
        "smtpPort": cfg.smtp_port,
        "useSsl": cfg.use_ssl,
        "sender": cfg.sender,
        "authCode": cfg.auth_code,
        "recipients": cfg.recipients or [],
        "notifyOnEveryQuery": cfg.notify_on_every_query,
        "cooldownMinutes": cfg.cooldown_minutes,
    }
    _write_raw_json(path, data)


def save_app_config(path: Path, cfg: AppConfig) -> None:
    data = _read_raw_json(path) if path.exists() else {}
    data["account"] = {
        "name": cfg.credentials.username,
        "password": cfg.credentials.password,
    }
    data["query"] = {
        "elcsysId": cfg.target.elcsys_id,
        "campusName": cfg.target.campus_name,
        "districtKeyword": cfg.target.district_keyword,
        "buildingKeyword": cfg.target.building_keyword,
        "floorName": cfg.target.floor_name,
        "roomName": cfg.target.room_name,
        "displayBuilding": cfg.target.display_building,
        "displaySubBuilding": cfg.target.display_sub_building,
    }
    if cfg.auto_query is not None:
        data["autoQuery"] = {
            "enabled": cfg.auto_query.enabled,
            "times": cfg.auto_query.times,
            "warningThreshold": cfg.auto_query.warning_threshold,
        }
    if cfg.email is not None:
        data["email"] = {
            "enabled": cfg.email.enabled,
            "smtpHost": cfg.email.smtp_host,
            "smtpPort": cfg.email.smtp_port,
            "useSsl": cfg.email.use_ssl,
            "sender": cfg.email.sender,
            "authCode": cfg.email.auth_code,
            "recipients": cfg.email.recipients or [],
            "notifyOnEveryQuery": cfg.email.notify_on_every_query,
            "cooldownMinutes": cfg.email.cooldown_minutes,
        }
    _write_raw_json(path, data)
