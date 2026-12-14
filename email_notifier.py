"""邮件提醒模块：支持 SSL / STARTTLS、多收件人、测试邮件与告警冷却。"""

from __future__ import annotations

import json
import logging
import re
import smtplib
import socket
import ssl
from datetime import datetime, timedelta
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate
from pathlib import Path

from config import ALERT_STATE_FILE
from exceptions import EmailNotifyError
from models import ElectricResult, EmailConfig

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SMTP_TIMEOUT = 15


def validate_email_config(cfg: EmailConfig) -> None:
    if not cfg.smtp_host.strip():
        raise EmailNotifyError("SMTP 服务器地址不能为空（例如 smtp.qq.com）")
    if cfg.smtp_port <= 0 or cfg.smtp_port > 65535:
        raise EmailNotifyError("SMTP 端口无效，应为 1~65535（常用 465 或 587）")
    if not cfg.sender.strip() or not _EMAIL_RE.match(cfg.sender.strip()):
        raise EmailNotifyError("发件人邮箱格式不正确")
    if not cfg.auth_code.strip():
        raise EmailNotifyError("邮箱授权码 / SMTP 密码不能为空")
    recipients = [r.strip() for r in (cfg.recipients or []) if r.strip()]
    if not recipients:
        raise EmailNotifyError("至少需要填写一个收件人邮箱")
    invalid = [r for r in recipients if not _EMAIL_RE.match(r)]
    if invalid:
        raise EmailNotifyError(f"收件人邮箱格式不正确: {', '.join(invalid)}")


def _format_room_label(result: ElectricResult) -> str:
    parts = [result.campus, result.building, result.sub_building, result.floor, result.room]
    return " ".join(part for part in parts if part)


def _build_message(
    cfg: EmailConfig,
    subject: str,
    plain_body: str,
    html_body: str,
) -> MIMEMultipart:
    recipients = [r.strip() for r in (cfg.recipients or []) if r.strip()]
    msg = MIMEMultipart("alternative")
    msg["Subject"] = str(Header(subject, "utf-8"))
    msg["From"] = formataddr((str(Header("YNU 电费监测", "utf-8")), cfg.sender.strip()))
    msg["To"] = ", ".join(recipients)
    msg["Date"] = formatdate(localtime=True)
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    return msg


def _send_via_smtp(cfg: EmailConfig, msg: MIMEMultipart) -> None:
    validate_email_config(cfg)
    recipients = [r.strip() for r in (cfg.recipients or []) if r.strip()]
    host = cfg.smtp_host.strip()
    port = int(cfg.smtp_port)

    try:
        if cfg.use_ssl:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=context) as server:
                server.login(cfg.sender.strip(), cfg.auth_code.strip())
                server.sendmail(cfg.sender.strip(), recipients, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT) as server:
                server.ehlo()
                context = ssl.create_default_context()
                server.starttls(context=context)
                server.ehlo()
                server.login(cfg.sender.strip(), cfg.auth_code.strip())
                server.sendmail(cfg.sender.strip(), recipients, msg.as_string())
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailNotifyError(
            "SMTP 认证失败：请检查发件邮箱与授权码（QQ/163/Gmail 等需在邮箱设置中开启 SMTP 并使用授权码，而非登录密码）"
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailNotifyError("收件人地址被服务器拒绝，请检查收件人邮箱是否正确") from exc
    except smtplib.SMTPConnectError as exc:
        raise EmailNotifyError(f"无法连接 SMTP 服务器 {host}:{port}，请检查主机地址、端口和 SSL 设置") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise EmailNotifyError(f"连接 SMTP 服务器 {host}:{port} 超时，请检查网络或端口/SSL 匹配情况") from exc
    except OSError as exc:
        raise EmailNotifyError(f"SMTP 网络异常: {exc}") from exc
    except smtplib.SMTPException as exc:
        raise EmailNotifyError(f"邮件发送失败: {exc}") from exc


def _load_alert_state(state_path: Path = ALERT_STATE_FILE) -> dict[str, str]:
    if not state_path.exists():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_alert_state(state: dict[str, str], state_path: Path = ALERT_STATE_FILE) -> None:
    try:
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        logging.debug("写入邮件冷却状态文件失败", exc_info=True)


def _is_in_cooldown(key: str, cooldown_minutes: int, state_path: Path = ALERT_STATE_FILE) -> bool:
    if cooldown_minutes <= 0:
        return False
    state = _load_alert_state(state_path)
    last_iso = state.get(key)
    if not last_iso:
        return False
    try:
        last_dt = datetime.fromisoformat(last_iso)
    except ValueError:
        return False
    return datetime.now() - last_dt < timedelta(minutes=cooldown_minutes)


def _mark_alert_sent(key: str, state_path: Path = ALERT_STATE_FILE) -> None:
    state = _load_alert_state(state_path)
    state[key] = datetime.now().isoformat(timespec="seconds")
    _save_alert_state(state, state_path)


def _render_html_card(
    badge_text: str,
    badge_bg: str,
    badge_fg: str,
    headline: str,
    value_text: str,
    room_label: str,
    details: list[tuple[str, str]],
    footer_note: str,
) -> str:
    rows_html = "".join(
        f"""
        <tr>
          <td style="padding:10px 0;color:#526074;font-size:14px;border-bottom:1px solid #E8EDF3;">{k}</td>
          <td style="padding:10px 0;color:#101828;font-size:14px;font-weight:600;text-align:right;border-bottom:1px solid #E8EDF3;">{v}</td>
        </tr>
        """
        for k, v in details
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:24px;background:#F2F4F7;font-family:'PingFang SC','Microsoft YaHei',sans-serif;color:#101828;">
  <div style="max-width:520px;margin:0 auto;background:#FFFFFF;border:1px solid #DCE2EA;border-radius:12px;overflow:hidden;">
    <div style="padding:24px 28px;border-bottom:1px solid #E8EDF3;">
      <span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{badge_bg};color:{badge_fg};font-size:12px;font-weight:600;">{badge_text}</span>
      <h2 style="margin:12px 0 4px;font-size:20px;line-height:1.35;color:#101828;">{headline}</h2>
      <p style="margin:0;font-size:13px;color:#526074;">{room_label}</p>
    </div>
    <div style="padding:24px 28px;">
      <div style="padding:18px 20px;background:#F8FAFC;border:1px solid #E8EDF3;border-radius:10px;margin-bottom:20px;">
        <div style="font-size:12px;color:#526074;margin-bottom:4px;">当前剩余电量</div>
        <div style="font-size:34px;font-weight:700;letter-spacing:-0.02em;color:{badge_fg};">{value_text}</div>
      </div>
      <table style="width:100%;border-collapse:collapse;">
        {rows_html}
      </table>
      <p style="margin:20px 0 0;font-size:13px;line-height:1.6;color:#526074;">{footer_note}</p>
    </div>
  </div>
</body>
</html>"""


def send_test_email(cfg: EmailConfig, room_label: str = "当前配置宿舍") -> None:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    subject = "【YNU 电费监测】测试邮件发送成功"
    plain_body = (
        f"这是一封来自 YNU 电费监测的测试邮件。\n"
        f"监控目标：{room_label}\n"
        f"发件服务器：{cfg.smtp_host}:{cfg.smtp_port} ({'SSL' if cfg.use_ssl else 'STARTTLS'})\n"
        f"发送时间：{now_str}\n"
        f"当你收到这封邮件时，说明邮件提醒配置已生效。"
    )
    html_body = _render_html_card(
        badge_text="连接正常",
        badge_bg="#E6F4F1",
        badge_fg="#0F766E",
        headline="邮件提醒通道测试成功",
        value_text="SMTP 已连通",
        room_label=room_label,
        details=[
            ("SMTP 服务器", f"{cfg.smtp_host}:{cfg.smtp_port}"),
            ("加密方式", "SSL" if cfg.use_ssl else "STARTTLS"),
            ("收件人数", f"{len(cfg.recipients or [])} 人"),
            ("发送时间", now_str),
        ],
        footer_note="后续当宿舍剩余电量低于设定的告警阈值时，系统会自动向当前收件人列表发送提醒邮件。",
    )
    msg = _build_message(cfg, subject, plain_body, html_body)
    _send_via_smtp(cfg, msg)
    logging.info("测试邮件发送成功 -> %s", ", ".join(cfg.recipients or []))


def send_electric_email_if_needed(
    cfg: EmailConfig | None,
    result: ElectricResult,
    numeric_value: float | None,
    threshold: float | None,
    *,
    force: bool = False,
    state_path: Path = ALERT_STATE_FILE,
) -> tuple[bool, str]:
    """根据电量结果与邮件配置决定是否发送邮件。返回 (是否已发送, 说明)。"""
    if cfg is None or not cfg.enabled:
        return False, "邮件提醒未开启"

    is_low = numeric_value is not None and threshold is not None and numeric_value < threshold
    if not is_low and not cfg.notify_on_every_query:
        return False, "当前电量充足且未开启常规日报"

    room_label = _format_room_label(result)
    unit = result.unit or "度"
    value_text = f"{result.value} {unit}" if result.value is not None else "未知"
    query_time = result.update_time or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cooldown_key = f"low:{result.room_id or room_label}"

    if is_low:
        if not force and _is_in_cooldown(cooldown_key, cfg.cooldown_minutes, state_path=state_path):
            msg = f"低电量邮件处于冷却期（{cfg.cooldown_minutes} 分钟），已跳过重复发送"
            logging.info(msg)
            return False, msg

        subject = f"【电量不足提醒】{result.sub_building or result.building} {result.room} 仅剩 {value_text}"
        plain_body = (
            f"宿舍电量低告警\n"
            f"宿舍位置：{room_label}\n"
            f"当前剩余电量：{value_text}\n"
            f"告警阈值：{threshold} {unit}\n"
            f"查询时间：{query_time}\n"
            f"请及时通过云南大学一卡通系统充值电费，避免断电。"
        )
        html_body = _render_html_card(
            badge_text="低电量告警",
            badge_bg="#FFF1EB",
            badge_fg="#C2410C",
            headline="宿舍电量已低于设定阈值",
            value_text=value_text,
            room_label=room_label,
            details=[
                ("告警阈值", f"{threshold} {unit}"),
                ("差额", f"低于阈值 {round(threshold - numeric_value, 2)} {unit}"),
                ("房间编号", result.room_id or "-"),
                ("查询时间", query_time),
            ],
            footer_note="请及时登录云南大学一卡通平台（ecard.ynu.edu.cn）或校园卡小程序完成购电。",
        )
        msg_obj = _build_message(cfg, subject, plain_body, html_body)
        _send_via_smtp(cfg, msg_obj)
        _mark_alert_sent(cooldown_key, state_path=state_path)
        logging.info("低电量告警邮件发送成功 -> %s", ", ".join(cfg.recipients or []))
        return True, "低电量告警邮件已发送"

    # 常规查询日报
    subject = f"【电费查询简报】{result.sub_building or result.building} {result.room} 剩余 {value_text}"
    threshold_text = f"{threshold} {unit}" if threshold is not None else "未设置"
    plain_body = (
        f"宿舍电费查询结果\n"
        f"宿舍位置：{room_label}\n"
        f"当前剩余电量：{value_text}\n"
        f"告警阈值：{threshold_text}\n"
        f"查询时间：{query_time}\n"
    )
    html_body = _render_html_card(
        badge_text="定时简报",
        badge_bg="#E6F4F1",
        badge_fg="#0F766E",
        headline="宿舍电费例行查询结果",
        value_text=value_text,
        room_label=room_label,
        details=[
            ("告警阈值", threshold_text),
            ("当前状态", "电量充足"),
            ("房间编号", result.room_id or "-"),
            ("查询时间", query_time),
        ],
        footer_note="如需仅在低于阈值时收信，可在可视化控制面板的「邮件提醒」中关闭「每次查询都发送简报」。",
    )
    msg_obj = _build_message(cfg, subject, plain_body, html_body)
    _send_via_smtp(cfg, msg_obj)
    logging.info("电费查询简报邮件发送成功 -> %s", ", ".join(cfg.recipients or []))
    return True, "查询简报邮件已发送"
