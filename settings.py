import os
from dataclasses import dataclass
from typing import List, Optional


class SettingsError(Exception):
    """Raised when required settings are missing or invalid."""


def parse_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    token: str
    debug: bool = False
    bark_device_key: Optional[str] = None
    bark_server_url: Optional[str] = None
    server3_send_key: Optional[str] = None
    smtp_host: Optional[str] = None
    smtp_port: int = 465
    smtp_user: Optional[str] = None
    smtp_pass: Optional[str] = None
    mail_to: Optional[str] = None

    @classmethod
    def load(cls) -> "Settings":
        token = os.getenv("TOKEN")
        if not token:
            raise SettingsError("TOKEN is required but missing.")

        try:
            smtp_port = int(os.getenv("SMTP_PORT", "465") or 465)
        except ValueError:
            smtp_port = 465

        return cls(
            token=token,
            debug=parse_bool(os.getenv("DEBUG", "")),
            bark_device_key=os.getenv("BARK_DEVICE_KEY"),
            bark_server_url=os.getenv("BARK_SERVER_URL"),
            server3_send_key=os.getenv("SERVER3_SEND_KEY"),
            smtp_host=os.getenv("SMTP_HOST"),
            smtp_port=smtp_port,
            smtp_user=os.getenv("SMTP_USER"),
            smtp_pass=os.getenv("SMTP_PASS"),
            mail_to=os.getenv("MAIL_TO"),
        )

    def sensitive_values(self) -> List[str]:
        """Values that should be redacted from logs."""
        return [
            value for value in [
                self.token,
                self.bark_device_key,
                self.bark_server_url,
                self.server3_send_key,
                self.smtp_pass,
            ] if value
        ]
