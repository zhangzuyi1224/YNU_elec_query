"""数据模型定义。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Credentials:
    username: str
    password: str


@dataclass
class DormQueryTarget:
    elcsys_id: str
    campus_name: str
    district_keyword: str
    building_keyword: str
    floor_name: str
    room_name: str
    display_building: str
    display_sub_building: str


@dataclass
class AutoQueryConfig:
    enabled: bool
    times: list[str]
    warning_threshold: float | None


@dataclass
class EmailConfig:
    enabled: bool = False
    smtp_host: str = "smtp.qq.com"
    smtp_port: int = 465
    use_ssl: bool = True
    sender: str = ""
    auth_code: str = ""
    recipients: list[str] | None = None
    notify_on_every_query: bool = False
    cooldown_minutes: int = 360

    def __post_init__(self) -> None:
        if self.recipients is None:
            self.recipients = []


@dataclass
class AppConfig:
    credentials: Credentials
    target: DormQueryTarget
    auto_query: AutoQueryConfig | None = None
    email: EmailConfig | None = None


@dataclass
class ElectricResult:
    campus: str
    building: str
    sub_building: str
    floor: str
    room: str
    room_id: str
    value: str | None
    unit: str | None
    update_time: str | None
    raw: Any
