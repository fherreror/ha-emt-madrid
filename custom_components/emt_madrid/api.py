"""Asynchronous MobilityLabs client."""

import asyncio
from datetime import datetime
from time import monotonic
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession, ClientTimeout

BASE = "https://openapi.emtmadrid.es"
MADRID = ZoneInfo("Europe/Madrid")
TIMEOUT = ClientTimeout(total=20)


class EMTError(Exception):
    """EMT response unavailable or invalid."""

    translation_key = "api_unavailable"


class InvalidAuth(EMTError):
    """EMT explicitly rejected the account."""


class ExpiredSession(EMTError):
    """The access token is no longer accepted."""


class QuotaExceeded(EMTError):
    """Pause shared API calls after a quota response."""

    translation_key = "quota"


class Client:
    def __init__(self, session: ClientSession, email: str, password: str) -> None:
        self.session = session
        self.email = email
        self.password = password
        self.token: str | None = None
        self.lock = asyncio.Lock()
        self.retry_after = 0.0

    async def request(
        self, path: str, headers: dict[str, str], body: dict[str, str] | None = None
    ) -> dict[str, Any]:
        if monotonic() < self.retry_after:
            raise QuotaExceeded("EMT request limit reached")
        try:
            async with self.session.request(
                "POST" if body is not None else "GET",
                BASE + path,
                headers=headers,
                json=body,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status == 429:
                    delay = response.headers.get("Retry-After", "")
                    self.retry_after = monotonic() + (
                        max(60, int(delay)) if delay.isdigit() else 900
                    )
                    raise QuotaExceeded("EMT request limit reached")
                if response.status == 401:
                    if "accessToken" in headers:
                        raise ExpiredSession("Session expired")
                    raise InvalidAuth("Account rejected")
                if response.status != 200:
                    raise EMTError(f"EMT HTTP {response.status}")
                result = await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError) as err:
            raise EMTError("EMT is temporarily unavailable") from err
        if not isinstance(result, dict):
            raise EMTError("Unexpected EMT response")
        if str(result.get("code")).lstrip("0") == "98":
            self.retry_after = monotonic() + 900
            raise QuotaExceeded("EMT request limit reached")
        return result

    async def authenticate(self) -> str:
        async with self.lock:
            if self.token:
                return self.token
            result = await self.request(
                "/v1/mobilitylabs/user/login/",
                {
                    "email": self.email,
                    "password": self.password,
                },
            )
            code = str(result.get("code")).lstrip("0")
            if code in {"89", "92"}:
                raise InvalidAuth("Account rejected")
            rows = result.get("data")
            token = (
                rows[0].get("accessToken")
                if isinstance(rows, list) and rows and isinstance(rows[0], dict)
                else None
            )
            if code not in {"", "1"} or not isinstance(token, str) or not token.strip():
                raise EMTError("Login response did not contain a valid session")
            self.token = token
            return token

    async def rows(
        self,
        path: str,
        body: dict[str, str] | None = None,
        *,
        allow_empty_arrivals: bool = False,
    ) -> list[dict[str, Any]]:
        for _ in range(2):
            token = await self.authenticate()
            try:
                result = await self.request(path, {"accessToken": token}, body)
                code = str(result.get("code")).lstrip("0")
                if code == "80":
                    raise ExpiredSession("Invalid session")
                data = result.get("data")
                if (
                    allow_empty_arrivals
                    and code == "1"
                    and isinstance(data, list)
                    and data
                    and all(isinstance(row, dict) and row.get("Arrive") == [] for row in data)
                ):
                    return []
                if code != "" or not isinstance(data, list):
                    raise EMTError(f"Unexpected EMT result ({code})")
                if not all(isinstance(row, dict) for row in data):
                    raise EMTError("Unexpected EMT records")
                return data
            except ExpiredSession:
                if self.token == token:
                    self.token = None
        raise EMTError("Session renewal failed")

    async def catalog(self) -> dict[str, dict[str, Any]]:
        day = datetime.now(MADRID).strftime("%Y%m%d")
        rows = await self.rows(f"/v2/transport/busemtmad/lines/info/{day}/")
        try:
            return {str(r["line"]): r for r in rows if r.get("label")}
        except KeyError as err:
            raise EMTError("Invalid line catalogue") from err

    async def stops(self, line: str, direction: str) -> dict[str, str]:
        rows = await self.rows(
            f"/v1/transport/busemtmad/lines/{quote(line, safe='')}/stops/{direction}/"
        )
        try:
            return {
                str(stop["stop"]): stop["name"] for row in rows for stop in row["stops"]
            }
        except (KeyError, TypeError) as err:
            raise EMTError("Invalid stops list") from err

    async def stop_lines(self, stop: str) -> list[str]:
        rows = await self.rows(
            f"/v2/transport/busemtmad/stops/arroundstop/{quote(stop, safe='')}/0/"
        )
        try:
            row = next(r for r in rows if str(r["stopId"]) == stop)
            return list(dict.fromkeys(str(line["label"]) for line in row["lines"]))
        except (KeyError, TypeError, StopIteration) as err:
            raise EMTError("Stop details unavailable") from err

    async def arrivals(self, stop: str) -> dict[str, list[dict[str, Any]]]:
        rows = await self.rows(
            f"/v2/transport/busemtmad/stops/{quote(stop, safe='')}/arrives/",
            {
                "cultureInfo": "ES",
                "Text_StopRequired_YN": "N",
                "Text_EstimationsRequired_YN": "Y",
                "Text_IncidencesRequired_YN": "N",
                "DateTime_Referenced_Incidencies_YYYYMMDD": datetime.now(
                    MADRID
                ).strftime("%Y%m%d"),
            },
            allow_empty_arrivals=True,
        )
        groups: dict[str, list[dict[str, Any]]] = {}
        try:
            for row in rows:
                for bus in row["Arrive"]:
                    estimate = bus.get("estimateArrive")
                    if estimate is None or str(estimate) == "888888":
                        continue
                    groups.setdefault(str(bus["line"]), []).append(bus)
            for buses in groups.values():
                buses.sort(key=lambda bus: int(bus["estimateArrive"]))
        except (KeyError, TypeError, ValueError) as err:
            raise EMTError("Unexpected arrivals data") from err
        return groups
