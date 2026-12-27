import os
import sys
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

import requests
from loguru import logger
from pydantic import BaseModel, Field

from ext_notification import NotificationService
from logging_utils import configure_logger
from settings import Settings, SettingsError, parse_bool


class Response(BaseModel):
    code: int = Field(..., alias="code", description="返回值")
    msg: str = Field(..., alias="msg", description="提示信息")
    success: Optional[bool] = Field(None, alias="success", description="token有时才有")
    data: Optional[Any] = Field(None, alias="data", description="请求成功才有")


class KurobbsClientException(Exception):
    """Custom exception for Kurobbs client errors."""


class KurobbsClient:
    FIND_ROLE_LIST_API_URL = "https://api.kurobbs.com/gamer/role/default"
    SIGN_URL = "https://api.kurobbs.com/encourage/signIn/v2"
    USER_SIGN_URL = "https://api.kurobbs.com/user/signIn"
    SIGN_RECORD_URL = "https://api.kurobbs.com/encourage/signIn/queryRecordV2"
    USER_MINE_URL = "https://api.kurobbs.com/user/mineV2"

    def __init__(self, token: str):
        if not token:
            raise KurobbsClientException("TOKEN is required to call Kurobbs APIs.")

        self.token = token
        self.session = requests.Session()
        self.session.headers.update(
            {
                "osversion": "Android",
                "devcode": "2fba3859fe9bfe9099f2696b8648c2c6",
                "countrycode": "CN",
                "ip": "10.0.2.233",
                "model": "2211133C",
                "source": "h5",
                "lang": "zh-Hans",
                "version": "4.0.1",
                "versioncode": "401",
                "token": self.token,
                "content-type": "application/x-www-form-urlencoded; charset=utf-8",
                "accept-encoding": "gzip",
                "user-agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36", "origin": "https://www.kurobbs.com", "referer": "https://www.kurobbs.com/",
            }
        )
        self.result: Dict[str, str] = {}
        self.exceptions: List[Exception] = []

    def _post(self, url: str, data: Dict[str, Any]) -> Response:
        """Make a POST request to the specified URL with the given data."""
        try:
            response = self.session.post(url, data=data, timeout=15)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise KurobbsClientException(f"Request to {url} failed: {exc}") from exc

        try:
            res = Response.model_validate_json(response.content)
        except Exception as exc:  # noqa: BLE001
            raise KurobbsClientException(f"Failed to parse response from {url}") from exc

        logger.debug(
            "POST {} -> code={}, success={}, msg={}, data={}",
            url,
            res.code,
            res.success,
            res.msg,
            res.data,
        )
        return res

    def get_mine_info(self, type: int = 1) -> Dict[str, Any]:
        """Get mine info."""
        res = self._post(self.USER_MINE_URL, {"type": type})
        if not res.data:
            raise KurobbsClientException("User info is missing in response.")
        return res.data

    def get_user_game_list(self, user_id: int) -> Dict[str, Any]:
        """Get the list of games for the user."""
        res = self._post(self.FIND_ROLE_LIST_API_URL, {"queryUserId": user_id})
        if not res.data:
            raise KurobbsClientException("User game list is missing in response.")
        return res.data

    def checkin(self) -> Response:
        """Perform the check-in operation."""
        mine_info = self.get_mine_info()
        user_game_list = self.get_user_game_list(user_id=mine_info.get("mine", {}).get("userId", 0))

        beijing_tz = ZoneInfo("Asia/Shanghai")
        beijing_time = datetime.now(beijing_tz)

        role_list = user_game_list.get("defaultRoleList") or []
        if not role_list:
            raise KurobbsClientException("No default role found for the user.")
        role_info = role_list[0]

        data = {
            "gameId": role_info.get("gameId", 2),
            "serverId": role_info.get("serverId"),
            "roleId": role_info.get("roleId", 0),
            "userId": role_info.get("userId", 0),
            "reqMonth": f"{beijing_time.month:02d}",
        }
        self.sign_data = data
        return self._post(self.SIGN_URL, data)

    def sign_in(self) -> Response:
        """Perform the sign-in operation."""
        return self._post(self.USER_SIGN_URL, {"gameId": 2})

    @staticmethod
    def _format_reward_data(data: Any) -> str:
        """从签到响应 data 中提取奖励名称和数量，未知结构不硬猜。"""
        if not isinstance(data, (dict, list)):
            return ""
        rewards: List[str] = []
        name_keys = ("goodsName", "goods_name", "rewardName", "reward_name", "itemName", "item_name", "name", "title")
        count_keys = ("goodsNum", "goods_num", "rewardNum", "reward_num", "itemNum", "item_num", "num", "count", "quantity", "amount")
        def walk(value: Any):
            if isinstance(value, dict):
                name = next((str(value[k]).strip() for k in name_keys if value.get(k) not in (None, "")), "")
                count = next((str(value[k]).strip() for k in count_keys if value.get(k) not in (None, "")), "")
                if name and name not in ("签到成功", "社区签到成功", "success"):
                    rewards.append(f"{name} ×{count}" if count else name)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(data)
        return "、".join(dict.fromkeys(rewards))

    def _process_sign_action(
        self,
        action_name: str,
        action_method: Callable[[], Response],
        success_message: str,
        failure_message: str,
    ):
        """Handle the common logic for sign-in actions."""
        resp = action_method()
        if resp.success:
            reward_text = self._format_reward_data(resp.data)
            message = f"{success_message}；获得奖励：{reward_text}" if reward_text else f"{success_message}；奖励详情：接口未返回"
            self.result[action_name] = message
            logger.info("{} -> {}", action_name, message)
        else:
            self.exceptions.append(KurobbsClientException(f"{failure_message}, {resp.msg}"))

    def _today_rewards(self) -> str:
        """读取今天的实际游戏签到奖励（名称 × 数量）。"""
        try:
            resp = self._post(self.SIGN_RECORD_URL, getattr(self, "sign_data", {}))
            today = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
            records = resp.data if isinstance(resp.data, list) else []
            rewards = []
            for item in records:
                if not isinstance(item, dict):
                    continue
                if not str(item.get("sigInDate", "")).startswith(today):
                    continue
                name = str(item.get("goodsName") or "").strip()
                num = item.get("goodsNum")
                if name:
                    rewards.append(f"{name} ×{num}" if num not in (None, "") else name)
            return "、".join(rewards)
        except Exception as exc:  # 奖励查询失败不能掩盖签到本身的结果
            logger.warning("查询签到奖励失败：{}", exc)
            return ""

    def start(self):
        """Start the sign-in process."""
        checkin_resp = self.checkin()
        reward_text = self._today_rewards()
        reward_suffix = f"；今日奖励：{reward_text}" if reward_text else "；今日奖励：未查询到"
        if checkin_resp.success:
            self.result["checkin"] = "游戏签到成功" + reward_suffix
        elif checkin_resp.code == 1511 or "重复签到" in checkin_resp.msg:
            self.result["checkin"] = "游戏今日已签到" + reward_suffix
        else:
            self.exceptions.append(KurobbsClientException(f"游戏签到失败, {checkin_resp.msg}"))
        logger.info(self.result.get("checkin", "游戏签到失败"))

        sign_resp = self.sign_in()
        if sign_resp.success:
            self.result["sign_in"] = "社区签到成功"
        elif "重复签到" in sign_resp.msg:
            self.result["sign_in"] = "社区今日已签到"
        else:
            self.exceptions.append(KurobbsClientException(f"社区签到失败, {sign_resp.msg}"))

        self._log()

    @property
    def msg(self) -> str:
        return ", ".join(self.result.values()) + "!" if self.result else ""

    def _log(self):
        """Log the results and raise exceptions if any."""
        if msg := self.msg:
            logger.info(msg)
        if self.exceptions:
            raise KurobbsClientException("; ".join(map(str, self.exceptions)))


def main():
    # Configure logging as early as possible to avoid leaking secrets in GitHub Actions logs.
    configure_logger(
        debug=parse_bool(os.getenv("DEBUG", "")),
        secrets=[
            os.getenv("TOKEN", ""),
            os.getenv("BARK_DEVICE_KEY", ""),
            os.getenv("BARK_SERVER_URL", ""),
            os.getenv("SERVER3_SEND_KEY", ""),
        ],
    )

    try:
        settings = Settings.load()
    except SettingsError as exc:
        logger.error(str(exc))
        sys.exit(1)

    notifier = NotificationService(settings)

    try:
        kurobbs = KurobbsClient(settings.token)
        kurobbs.start()
        if kurobbs.msg:
            notifier.send(kurobbs.msg)
            # 写入结果文件供汇总邮件读取
            import json as _json
            from datetime import datetime as _dt
            with open("result.json", "w", encoding="utf-8") as f:
                _json.dump({"project": "库街区", "ok": True, "message": kurobbs.msg, "time": _dt.now().strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
    except KurobbsClientException as e:
        logger.error(str(e))
        notifier.send(str(e))
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        logger.exception("An unexpected error occurred: {}", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
