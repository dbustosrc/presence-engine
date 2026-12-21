"""Clean, validated config and options flow for Presence Engine v1.0."""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .adapters.config_loader import load_configuration
from .const import (
    CONF_COMPARISON_MODE,
    CONF_CONFIGURATION,
    CONF_SAVE_DELAY,
    CONFIG_SCHEMA_VERSION,
    DEFAULT_COMPARISON_MODE,
    DEFAULT_SAVE_DELAY,
    DOMAIN,
)

DEFAULT_EMPTY_CONFIG: dict[str, Any] = {
    "schema_version": CONFIG_SCHEMA_VERSION,
    "areas": {},
    "adjacency": {},
    "identities": {},
    "cameras": {},
    "sources": [],
}


class PresenceEngineConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-instance setup and reconfiguration flow validated by domain loader."""

    VERSION = CONFIG_SCHEMA_VERSION

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Handle initial integration setup via validated JSON configuration."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self._handle_json_step(
            step_id="user",
            current_cfg=DEFAULT_EMPTY_CONFIG,
            user_input=user_input,
            is_reconfigure=False,
        )

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Reconfigure the existing instance without losing existing data."""
        entry = self._get_reconfigure_entry()
        current = deepcopy((entry.data or {}).get(CONF_CONFIGURATION) or DEFAULT_EMPTY_CONFIG)
        return await self._handle_json_step(
            step_id="reconfigure",
            current_cfg=current,
            user_input=user_input,
            is_reconfigure=True,
        )

    async def _handle_json_step(
        self,
        *,
        step_id: str,
        current_cfg: dict[str, Any],
        user_input: dict[str, Any] | None,
        is_reconfigure: bool,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            parsed, err = _parse_and_validate_json(user_input.get(CONF_CONFIGURATION, ""))
            if err is not None:
                errors[CONF_CONFIGURATION] = "invalid_configuration"
                detail = err
            else:
                assert parsed is not None
                if is_reconfigure:
                    entry = self._get_reconfigure_entry()
                    if (entry.data or {}).get(CONF_CONFIGURATION) == parsed:
                        return self.async_abort(reason="no_changes")
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={CONF_CONFIGURATION: parsed},
                    )
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Presence Engine",
                    data={CONF_CONFIGURATION: parsed},
                )

        display_cfg = _strip_sensitive_fields(current_cfg)
        default_json = (
            user_input.get(CONF_CONFIGURATION, "")
            if user_input is not None
            else json.dumps(display_cfg, indent=2, sort_keys=True)
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_CONFIGURATION, default=default_json): TextSelector(
                    TextSelectorConfig(multiline=True)
                )
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
            description_placeholders={"detail": detail},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> PresenceEngineOptionsFlow:
        """Return runtime-only options flow."""
        return PresenceEngineOptionsFlow()


class PresenceEngineOptionsFlow(OptionsFlowWithReload):
    """Lightweight runtime options (persistence debounce & diagnostic snapshot toggle)."""

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Configure runtime-only options without mutating topology."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options or {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_COMPARISON_MODE,
                    default=bool(options.get(CONF_COMPARISON_MODE, DEFAULT_COMPARISON_MODE)),
                ): bool,
                vol.Required(
                    CONF_SAVE_DELAY,
                    default=float(options.get(CONF_SAVE_DELAY, DEFAULT_SAVE_DELAY)),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=5,
                        max=300,
                        step=5,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


def _parse_and_validate_json(raw_text: Any) -> tuple[dict[str, Any] | None, str | None]:
    try:
        parsed = json.loads(raw_text) if isinstance(raw_text, str) else raw_text
        if not isinstance(parsed, dict):
            return None, "Configuration root must be a JSON object."
        load_configuration(parsed)
        return parsed, None
    except (json.JSONDecodeError, TypeError, ValueError) as err:
        return None, str(err)


def _strip_sensitive_fields(cfg: dict[str, Any]) -> dict[str, Any]:
    cleaned = deepcopy(cfg)
    frigate = cleaned.get("frigate")
    if isinstance(frigate, dict):
        frigate.pop("password", None)
    return cleaned
