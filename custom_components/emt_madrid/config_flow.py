"""Configure an account and choose monitored lines for each physical stop."""

from typing import Any, TypedDict, cast

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import Client, EMTError, InvalidAuth, QuotaExceeded
from .const import DOMAIN


class StopSettings(TypedDict):
    name: str
    lines: list[str]


def choose(options: dict[str, str], multiple: bool = False) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=str(value), label=str(label))
                for value, label in options.items()
            ],
            mode=SelectSelectorMode.DROPDOWN,
            multiple=multiple,
        )
    )


def failure(error: EMTError) -> str:
    if isinstance(error, InvalidAuth):
        return "invalid_auth"
    if isinstance(error, QuotaExceeded):
        return "quota"
    return "cannot_connect"


PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class EMTConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            data = {**user_input, "email": user_input["email"].strip()}
            await self.async_set_unique_id(data["email"].casefold())
            self._abort_if_unique_id_configured()
            try:
                await Client(async_get_clientsession(self.hass), **data).authenticate()
            except EMTError as err:
                errors["base"] = failure(err)
            else:
                return self.async_create_entry(title=data["email"], data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("email"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.EMAIL)
                    ),
                    vol.Required("password"): PASSWORD,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._credentials(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._credentials(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _credentials(
        self, step: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                await Client(
                    async_get_clientsession(self.hass),
                    entry.data["email"],
                    user_input["password"],
                ).authenticate()
            except EMTError as err:
                errors["base"] = failure(err)
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )
        return self.async_show_form(
            step_id=step,
            data_schema=vol.Schema(
                {
                    vol.Required("password"): PASSWORD,
                }
            ),
            errors=errors,
            description_placeholders={"email": entry.data["email"]},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> config_entries.OptionsFlow:
        return StopOptions()


class StopOptions(config_entries.OptionsFlow):
    def __init__(self) -> None:
        self.catalog: dict[str, dict[str, Any]] = {}
        self.stations: dict[str, str] = {}
        self.line = ""
        self.stop = ""
        self.name = ""
        self.choices: list[str] = []
        self._client: Client | None = None

    @property
    def client(self) -> Client:
        if self._client is None:
            runtime = getattr(self.config_entry, "runtime_data", None)
            self._client = (
                runtime.client
                if runtime
                else Client(
                    async_get_clientsession(self.hass),
                    **self.config_entry.data,
                )
            )
        return self._client

    @property
    def saved(self) -> dict[str, StopSettings]:
        return cast(dict[str, StopSettings], self.config_entry.options.get("stops", {}))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = ["add"]
        if self.saved:
            options.extend(["edit", "remove"])
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        try:
            if not self.catalog:
                self.catalog = await self.client.catalog()
            if not self.catalog:
                errors["base"] = "no_results"
            elif user_input and user_input.get("line") in self.catalog:
                self.line = user_input["line"]
                return await self.async_step_direction()
        except EMTError as err:
            errors["base"] = failure(err)
        labels = {
            key: f"{v['label']} · {v.get('nameA', '')} – {v.get('nameB', '')}"
            for key, v in self.catalog.items()
        }
        schema = {vol.Required("line"): choose(labels)} if labels else {}
        return self.async_show_form(
            step_id="add", data_schema=vol.Schema(schema), errors=errors
        )

    async def async_step_direction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        line = self.catalog[self.line]
        directions = {
            "1": (line.get("nameB") or "").strip() or "B",
            "2": (line.get("nameA") or "").strip() or "A",
        }
        errors = {}
        if user_input and user_input["direction"] in directions:
            try:
                self.stations = await self.client.stops(
                    self.line, user_input["direction"]
                )
            except EMTError as err:
                errors["base"] = failure(err)
            else:
                if self.stations:
                    return await self.async_step_stop()
                errors["base"] = "no_results"
        return self.async_show_form(
            step_id="direction",
            data_schema=vol.Schema(
                {
                    vol.Required("direction"): choose(directions),
                }
            ),
            errors=errors,
        )

    async def async_step_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._pick_stop("stop", self.stations, user_input)

    async def async_step_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._pick_stop(
            "edit", {k: v["name"] for k, v in self.saved.items()}, user_input
        )

    async def _pick_stop(
        self, step: str, stations: dict[str, str], user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input and user_input["stop"] in stations:
            self.stop = user_input["stop"]
            self.name = stations[self.stop]
            try:
                self.choices = await self.client.stop_lines(self.stop)
            except EMTError as err:
                errors["base"] = failure(err)
            else:
                if self.choices:
                    return await self.async_step_lines()
                errors["base"] = "no_results"
        return self.async_show_form(
            step_id=step,
            data_schema=vol.Schema(
                {
                    vol.Required("stop"): choose(
                        {k: f"{k} · {v}" for k, v in stations.items()}
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_lines(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            lines = list(dict.fromkeys(user_input["lines"]))
            if lines and set(lines).issubset(self.choices):
                return self.finish(
                    {**self.saved, self.stop: {"name": self.name, "lines": lines}}
                )
            errors["base"] = "select_lines"
        saved_stop = self.saved.get(self.stop)
        selected = saved_stop["lines"] if saved_stop else []
        default = [x for x in selected if x in self.choices]
        return self.async_show_form(
            step_id="lines",
            description_placeholders={"stop": f"{self.stop} · {self.name}"},
            data_schema=vol.Schema(
                {
                    vol.Required("lines", default=default): choose(
                        {v: v for v in self.choices}, multiple=True
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input and user_input["stop"] in self.saved:
            return self.finish(
                {k: v for k, v in self.saved.items() if k != user_input["stop"]}
            )
        return self.async_show_form(
            step_id="remove",
            data_schema=vol.Schema(
                {
                    vol.Required("stop"): choose(
                        {k: f"{k} · {v['name']}" for k, v in self.saved.items()}
                    ),
                }
            ),
        )

    def finish(self, stops: dict[str, StopSettings]) -> ConfigFlowResult:
        return self.async_create_entry(
            title="", data={**self.config_entry.options, "stops": stops}
        )
