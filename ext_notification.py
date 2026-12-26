import smtplib
from email.header import Header
from email.mime.text import MIMEText

import requests
from loguru import logger
from serverchan_sdk import sc_send

from settings import Settings


class NotificationService:
    """Aggregate notification channels for GitHub Actions."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, message: str):
        title = "库街区自动签到任务"
        delivered = [
            self._send_bark(title, message),
            self._send_server3(title, message),
            self._send_email(title, message),
        ]
        if not any(delivered):
            logger.debug("No notification channel configured; skipped sending result.")

    def _send_bark(self, title: str, message: str) -> bool:
        if not self.settings.bark_device_key or not self.settings.bark_server_url:
            return False

        url = f"{self.settings.bark_server_url}/{self.settings.bark_device_key}/{title}/{message}"
        try:
            response = requests.get(url, timeout=10)
            logger.debug("Sent Bark notification, status={}", response.status_code)
        except requests.RequestException as exc:
            logger.warning("Failed to push Bark notification: {}", exc)
        return True

    def _send_server3(self, title: str, message: str) -> bool:
        if not self.settings.server3_send_key:
            return False

        try:
            response = sc_send(
                self.settings.server3_send_key,
                title,
                message,
                {"tags": "Github Action|库街区"},
            )
            logger.debug("Sent ServerChan3 notification: {}", response)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to push ServerChan3 notification: {}", exc)
        return True

    def _send_email(self, title: str, message: str) -> bool:
        """通过 SMTP 邮件发送签到结果。未配置时静默跳过。"""
        s = self.settings
        if not (s.smtp_host and s.smtp_user and s.smtp_pass):
            return False

        recipients = [x.strip() for x in (s.mail_to or s.smtp_user).split(",") if x.strip()]
        msg = MIMEText(message, "plain", "utf-8")
        msg["Subject"] = Header(title, "utf-8")
        msg["From"] = s.smtp_user
        msg["To"] = ", ".join(recipients)

        server = None
        try:
            if s.smtp_port == 465:
                server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=25)
            else:
                server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=25)
                server.starttls()
            server.login(s.smtp_user, s.smtp_pass)
            server.sendmail(s.smtp_user, recipients, msg.as_string())
            logger.info("Sent email notification to {}", ", ".join(recipients))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to push email notification: {}", exc)
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    pass
        return True
