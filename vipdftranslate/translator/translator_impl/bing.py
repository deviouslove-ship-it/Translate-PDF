import logging
import re

import requests
from requests.exceptions import RequestException
from tenacity import before_sleep_log
from tenacity import retry
from tenacity import retry_if_exception_type
from tenacity import stop_after_attempt
from tenacity import wait_exponential
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.translator.base_rate_limiter import BaseRateLimiter
from vipdftranslate.translator.base_translator import BaseTranslator

logger = logging.getLogger(__name__)


class BingTranslator(BaseTranslator):
    # https://github.com/immersive-translate/old-immersive-translate/blob/6df13da22664bea2f51efe5db64c63aca59c4e79/src/background/translationService.js
    name = "bing"
    lang_map = {"zh": "zh-Hans", "zh-cn": "zh-Hans", "zh-tw": "zh-Hant", "auto": "en"}

    def __init__(
        self,
        settings: SettingsModel,
        rate_limiter: BaseRateLimiter,
    ):
        super().__init__(settings, rate_limiter)
        self.session = requests.Session()
        self.endpoint = "https://www.bing.com/translator"
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",  # noqa: E501
        }

    def find_sid(self):
        response = self.session.get(self.endpoint, timeout=30)
        response.raise_for_status()
        url = response.url[:-10]
        ig_list = re.findall(r"\"ig\":\"(.*?)\"", response.text)
        iid_list = re.findall(r"data-iid=\"(.*?)\"", response.text)
        token_list = re.findall(
            r"params_AbusePreventionHelper\s=\s\[(.*?),\"(.*?)\",", response.text
        )
        if not ig_list or not iid_list or not token_list:
            raise RuntimeError(
                "Bing Translator đổi giao diện hoặc bị chặn. "
                "Thử lại sau hoặc dùng Google / DeepL / OpenAI."
            )
        key, token = token_list[0]
        return url, ig_list[0], iid_list[-1], key, token

    @retry(
        retry=retry_if_exception_type(RequestException),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=15),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def do_translate(self, text, rate_limit_params: dict = None):
        text = text[:1000]  # bing translate max length
        url, ig, iid, key, token = self.find_sid()
        response = self.session.post(
            f"{url}ttranslatev3?IG={ig}&IID={iid}",
            data={
                "fromLang": self.lang_in,
                "to": self.lang_out,
                "text": text,
                "token": token,
                "key": key,
            },
            headers=self.headers,
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        try:
            return payload[0]["translations"][0]["text"]
        except (IndexError, KeyError, TypeError) as e:
            raise RuntimeError(
                "Bing Translator không trả về bản dịch hợp lệ. Thử engine khác."
            ) from e
