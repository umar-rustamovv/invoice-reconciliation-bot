"""Чтение 1С через OData. Взято из «Хафталик отчет автоматизация» (src/odata_client.py),
оставлено только нужное для закупок. Только GET: в базу бот ничего не пишет."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests

from src.config import env

DEFAULT_URL = "https://erp.example.com/trade/odata/standard.odata"
EMPTY_REF = "00000000-0000-0000-0000-000000000000"


class ODataError(RuntimeError):
    pass


class OData:
    def __init__(self, timeout: float = 60):
        self.base = env("ONEC_ODATA_URL", default=DEFAULT_URL).rstrip("/") + "/"
        user = env("ONEC_ODATA_USER", "1c_login")
        password = env("ONEC_ODATA_PASSWORD", "1c_password")
        if not user:
            raise ODataError("Нет логина 1С: впишите ONEC_ODATA_USER / ONEC_ODATA_PASSWORD в .env")
        # 1С ждёт логин и пароль в UTF-8.
        self.auth = (user.encode("utf-8"), password.encode("utf-8"))
        self.timeout = timeout

    def get(self, entity: str, **params) -> list[dict]:
        query = {"$format": "json", **{f"${k}": v for k, v in params.items() if v is not None}}
        # Пробел должен уйти как %20: «+» 1С читает буквально, и любой $filter падает.
        qs = "&".join(f"{k}={quote(str(v), safe=chr(39) + '(),:-')}" for k, v in query.items())
        url = self.base + quote(entity, safe="/(),='$:") + "?" + qs
        for attempt in range(4):
            try:
                resp = requests.get(url, auth=self.auth, timeout=self.timeout)
                if resp.status_code not in (502, 503, 504):
                    break
                error = f"HTTP {resp.status_code}"
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as e:
                error = type(e).__name__
            if attempt == 3:
                raise ODataError(f"нет связи с 1С ({error})")
            time.sleep(2 + 3 * attempt)
        if resp.status_code == 401:
            raise ODataError("1С ответила 401: неверный логин/пароль или у пользователя нет прав на закупки")
        if not resp.ok:
            raise ODataError(f"1С ответила {resp.status_code} на {entity}: {resp.text[:300]}")
        resp.encoding = "utf-8"
        return resp.json().get("value", [])

    def by_keys(self, entity: str, keys, select: str, batch: int = 20) -> dict[str, dict]:
        """{Ref_Key: строка} только для нужных ссылок: справочники большие, целиком не листаем."""
        need = sorted({k for k in keys if k and k != EMPTY_REF})
        parts = [need[i:i + batch] for i in range(0, len(need), batch)]

        def load(part):
            return self.get(entity, select=f"Ref_Key,{select}",
                            filter=" or ".join(f"Ref_Key eq guid'{k}'" for k in part))

        with ThreadPoolExecutor(6) as pool:
            return {r["Ref_Key"]: r for rows in pool.map(load, parts) for r in rows}
