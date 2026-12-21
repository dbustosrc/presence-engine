"""Graphical menu-driven config and options flow for Presence Engine v1.1."""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import area_registry as ar, floor_registry as fr
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    selector,
)

from .adapters.config_loader import load_configuration
from .const import (
    CONF_AWAY_GRACE,
    CONF_BLE_DEBOUNCE,
    CONF_COMPARISON_MODE,
    CONF_CONFIGURATION,
    CONF_FACE_HOLD,
    CONF_HEALTH_DEBOUNCE,
    CONF_SAVE_DELAY,
    CONF_VIRTUAL_HOLD,
    CONFIG_SCHEMA_VERSION,
    DEFAULT_COMPARISON_MODE,
    DEFAULT_SAVE_DELAY,
    DOMAIN,
)
from .domain.policies import EnginePolicies
from .infrastructure.config_draft import (
    SUPPORTED_ADAPTERS,
    ConfigDraft,
    mapping_to_rows,
    rows_to_mapping,
)


def _select(options: list[Any], *, multiple: bool = False, custom: bool = False) -> Any:
    opts = list(options)
    use_dicts = any(isinstance(v, dict) for v in opts)
    if use_dicts:
        opts = [v if isinstance(v, dict) else {"value": str(v), "label": str(v)} for v in opts]
    cfg: dict[str, Any] = {
        "options": opts,
        "multiple": multiple,
        "custom_value": custom,
        "mode": "dropdown",
    }
    if not use_dicts:
        cfg["translation_key"] = "choices"
    return selector({"select": cfg})


def _kv_selector(value_selector: dict[str, Any]) -> Any:
    return selector(
        {
            "object": {
                "multiple": True,
                "label_field": "key",
                "fields": {
                    "key": {"label": "Key / Entity", "required": True, "selector": {"text": {}}},
                    "value": {"label": "Mapped Area", "required": False, "selector": value_selector},
                },
            }
        }
    )


def _opt_field(
    schema: dict[Any, Any],
    name: str,
    control: Any,
    default: Any = None,
    *,
    required: bool = False,
) -> None:
    marker = vol.Required if required else vol.Optional
    if default is not None and default != "":
        schema[marker(name, default=default)] = control
    else:
        schema[marker(name)] = control


class PresenceEngineConfigFlow(ConfigFlow, domain=DOMAIN):
    """Graphical setup & reconfiguration flow with optional JSON import/export."""

    VERSION = CONFIG_SCHEMA_VERSION

    def __init__(self) -> None:
        self._draft = ConfigDraft()
        self._reconfiguring = False
        self._selected_id = ""
        self._selected_adapter = "binary_presence"

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.async_step_menu()

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        self._reconfiguring = True
        entry = self._get_reconfigure_entry()
        self._draft = ConfigDraft((entry.data or {}).get(CONF_CONFIGURATION))
        # Keep API compatibility for programmatic JSON import.
        if user_input is not None and CONF_CONFIGURATION in user_input:
            res = await self.async_step_advanced(user_input)
            return await self.async_step_save({}) if not res.get("errors") else res
        return await self.async_step_menu()

    async def async_step_menu(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="menu",
            menu_options=["people", "areas", "sources", "cameras", "advanced", "save"],
        )

    async def async_step_people(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input["item"]
            if choice == "__back__":
                return await self.async_step_menu()
            self._selected_id = "" if choice == "__add__" else choice
            return await self.async_step_person_edit()
        items = [{"value": p, "label": p.replace("_", " ").title()} for p in self._draft.person_ids()]
        return self.async_show_form(
            step_id="people",
            data_schema=vol.Schema({vol.Required("item"): _select([*self._nav_choices(), *items])}),
        )

    async def async_step_person_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            try:
                pid = self._selected_id or str(user_input.get("person_id") or "")
                if user_input.get("remove") and self._selected_id:
                    self._draft.remove_person(self._selected_id)
                else:
                    self._draft.upsert_person(
                        pid,
                        person_entity=user_input.get("person_entity"),
                        bermuda_entity=user_input.get("bermuda_entity"),
                        wifi_entity=user_input.get("wifi_entity"),
                        gps_entities=list(user_input.get("gps_entities") or ()),
                        gps_ttl_seconds=int(user_input.get("gps_ttl_seconds", 900)),
                        face_names=list(user_input.get("face_names") or ()),
                    )
                return await self.async_step_menu()
            except (KeyError, TypeError, ValueError) as err:
                errors["base"] = "invalid_configuration"
                detail = str(err)

        profile = (
            self._draft.get_person_profile(self._selected_id)
            if self._selected_id
            else {"gps_entities": [], "gps_ttl_seconds": 900, "face_names": []}
        )
        schema: dict[Any, Any] = {}
        _opt_field(schema, "person_id", TextSelector(), self._selected_id, required=True)
        _opt_field(
            schema,
            "person_entity",
            selector({"entity": {"domain": "person"}}),
            profile.get("person_entity"),
        )
        _opt_field(
            schema,
            "bermuda_entity",
            selector({"entity": {"domain": "sensor", "integration": "bermuda"}}),
            profile.get("bermuda_entity"),
        )
        _opt_field(
            schema,
            "wifi_entity",
            selector({"entity": {"domain": "device_tracker"}}),
            profile.get("wifi_entity"),
        )
        _opt_field(
            schema,
            "gps_entities",
            selector({"entity": {"domain": "device_tracker", "multiple": True}}),
            profile.get("gps_entities") or [],
        )
        _opt_field(
            schema,
            "gps_ttl_seconds",
            NumberSelector(
                NumberSelectorConfig(min=60, max=7200, step=60, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
            ),
            profile.get("gps_ttl_seconds", 900),
        )
        _opt_field(
            schema,
            "face_names",
            selector({"text": {"multiple": True}}),
            profile.get("face_names") or [],
        )
        if self._selected_id:
            schema[vol.Optional("remove", default=False)] = bool
        return self.async_show_form(
            step_id="person_edit",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_areas(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input["item"]
            if choice == "__back__":
                return await self.async_step_menu()
            self._selected_id = "" if choice == "__add__" else choice
            return await self.async_step_area_edit()
        return self.async_show_form(
            step_id="areas",
            data_schema=vol.Schema(
                {vol.Required("item"): _select([*self._nav_choices(), *self._area_choices()])}
            ),
        )

    async def async_step_area_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            try:
                if user_input.get("remove") and self._selected_id:
                    self._draft.remove_area(self._selected_id)
                else:
                    aid = self._selected_id or user_input.get("ha_area") or user_input.get("area_id", "")
                    self._draft.upsert_area(
                        str(aid),
                        str(user_input.get("floor_id") or ""),
                        list(user_input.get("adjacent_areas") or ()),
                    )
                return await self.async_step_menu()
            except (KeyError, TypeError, ValueError) as err:
                errors["base"] = "invalid_configuration"
                detail = str(err)

        schema: dict[Any, Any] = {}
        _opt_field(schema, "area_id", TextSelector(), self._selected_id, required=bool(self._selected_id))
        if not self._selected_id:
            _opt_field(schema, "ha_area", selector({"area": {}}))
        _opt_field(
            schema,
            "floor_id",
            _select(self._floor_choices(), custom=True),
            self._draft.data["areas"].get(self._selected_id),
            required=True,
        )
        _opt_field(
            schema,
            "adjacent_areas",
            _select(self._area_choices(), multiple=True),
            self._draft.data["adjacency"].get(self._selected_id, []),
        )
        if self._selected_id:
            schema[vol.Optional("remove", default=False)] = bool
        return self.async_show_form(
            step_id="area_edit",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_cameras(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input["item"]
            if choice == "__back__":
                return await self.async_step_menu()
            self._selected_id = "" if choice == "__add__" else choice
            return await self.async_step_camera_edit()
        items = [{"value": c, "label": c} for c in self._draft.camera_ids()]
        return self.async_show_form(
            step_id="cameras",
            data_schema=vol.Schema({vol.Required("item"): _select([*self._nav_choices(), *items])}),
        )

    async def async_step_camera_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            try:
                if user_input.get("remove") and self._selected_id:
                    self._draft.remove_camera(self._selected_id)
                else:
                    cid = self._selected_id or str(user_input.get("camera_id") or "")
                    self._draft.upsert_camera(
                        cid,
                        floor_id=str(user_input.get("floor_id") or ""),
                        fixed_area=user_input.get("fixed_area"),
                        admission_mode=str(user_input.get("admission_mode") or "any_detection"),
                        zone_to_area=rows_to_mapping(user_input.get("zone_to_area")),
                        movement_entity_id=user_input.get("movement_entity_id"),
                        profile_entity_id=user_input.get("profile_entity_id"),
                        profile_to_area=rows_to_mapping(user_input.get("profile_to_area")),
                    )
                return await self.async_step_menu()
            except (KeyError, TypeError, ValueError) as err:
                errors["base"] = "invalid_configuration"
                detail = str(err)

        cam = self._draft.data["cameras"].get(self._selected_id, {})
        area_opts = self._area_choices()
        schema: dict[Any, Any] = {}
        _opt_field(schema, "camera_id", TextSelector(), self._selected_id, required=True)
        _opt_field(schema, "floor_id", _select(self._floor_choices(), custom=True), cam.get("floor"), required=True)
        _opt_field(schema, "fixed_area", _select(area_opts), cam.get("fixed_area"))
        _opt_field(
            schema,
            "admission_mode",
            _select(["any_detection", "mapped_current_zone"]),
            cam.get("admission_mode", "any_detection"),
            required=True,
        )
        _opt_field(
            schema,
            "zone_to_area",
            _kv_selector({"select": {"options": area_opts}}),
            mapping_to_rows(cam.get("zone_to_area")),
        )
        _opt_field(schema, "movement_entity_id", selector({"entity": {}}), cam.get("movement_entity_id"))
        _opt_field(schema, "profile_entity_id", selector({"entity": {}}), cam.get("profile_entity_id"))
        _opt_field(
            schema,
            "profile_to_area",
            _kv_selector({"select": {"options": area_opts}}),
            mapping_to_rows(cam.get("profile_to_area")),
        )
        if self._selected_id:
            schema[vol.Optional("remove", default=False)] = bool
        return self.async_show_form(
            step_id="camera_edit",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_sources(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input["item"]
            if choice == "__back__":
                return await self.async_step_menu()
            if choice == "__add__":
                self._selected_id = ""
                return await self.async_step_source_type()
            self._selected_id = choice
            src = self._draft.get_source(choice) or {}
            self._selected_adapter = str(src.get("adapter") or "binary_presence")
            return await self.async_step_source_edit()

        items = [
            {
                "value": s["source_id"],
                "label": f"{s['source_id']} · {s.get('adapter', '')}"
                + (" (off)" if not s.get("enabled", True) else ""),
            }
            for s in self._draft.data["sources"]
            if isinstance(s, dict) and s.get("source_id")
        ]
        return self.async_show_form(
            step_id="sources",
            data_schema=vol.Schema({vol.Required("item"): _select([*self._nav_choices(), *items])}),
        )

    async def async_step_source_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._selected_adapter = str(user_input["adapter"])
            return await self.async_step_source_edit()
        return self.async_show_form(
            step_id="source_type",
            data_schema=vol.Schema({vol.Required("adapter"): _select(list(SUPPORTED_ADAPTERS))}),
        )

    async def async_step_source_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        existing = self._draft.get_source(self._selected_id) if self._selected_id else {}
        adapter = str((existing or {}).get("adapter") or self._selected_adapter)
        is_mqtt = adapter in ("frigate_events", "frigate_face")

        if user_input is not None:
            try:
                if user_input.get("remove") and self._selected_id:
                    self._draft.remove_source(self._selected_id)
                else:
                    sid = self._selected_id or str(user_input.get("source_id") or "")
                    opts_upd: dict[str, Any] = {}
                    if adapter == "mtr_count":
                        opts_upd["zone_areas"] = rows_to_mapping(
                            user_input.get("zone_areas"), allow_empty_as_none=True
                        )
                    elif adapter == "frigate_face":
                        opts_upd["recognition_threshold"] = float(
                            user_input.get("recognition_threshold", 0.9)
                        )
                    elif adapter == "source_health":
                        opts_upd["healthy_states"] = list(user_input.get("healthy_states") or ())
                        opts_upd["unhealthy_states"] = list(user_input.get("unhealthy_states") or ())

                    self._draft.upsert_source(
                        sid,
                        adapter=adapter,
                        enabled=bool(user_input.get("enabled", True)),
                        area=user_input.get("area"),
                        floor=user_input.get("floor"),
                        identity=user_input.get("identity"),
                        entity_ids=list(user_input.get("entity_ids") or ()),
                        topics=list(user_input.get("topics") or ()),
                        expires_after_seconds=user_input.get("expires_after_seconds"),
                        options_updates=opts_upd,
                    )
                return await self.async_step_menu()
            except (KeyError, TypeError, ValueError) as err:
                errors["base"] = "invalid_configuration"
                detail = str(err)

        opts = (existing or {}).get("options") or {}
        area_opts = self._area_choices()
        person_opts = [{"value": p, "label": p.replace("_", " ").title()} for p in self._draft.person_ids()]
        schema: dict[Any, Any] = {}
        _opt_field(schema, "source_id", TextSelector(), self._selected_id, required=True)
        schema[vol.Required("enabled", default=bool((existing or {}).get("enabled", True)))] = bool
        if is_mqtt:
            default_topic = ["frigate/events"] if adapter == "frigate_events" else ["frigate/tracked_object_update"]
            _opt_field(
                schema,
                "topics",
                selector({"text": {"multiple": True}}),
                (existing or {}).get("topics") or default_topic,
                required=True,
            )
        else:
            _opt_field(
                schema,
                "entity_ids",
                selector({"entity": {"multiple": True}}),
                (existing or {}).get("entity_ids") or [],
                required=True,
            )
        if adapter in ("binary_presence", "count", "bermuda_signal"):
            _opt_field(schema, "area", _select(area_opts), (existing or {}).get("area"))
        if adapter in ("bermuda_area", "bermuda_signal", "wifi_tracker", "gps_tracker", "person_home"):
            _opt_field(schema, "identity", _select(person_opts, custom=True), (existing or {}).get("identity"))
        if adapter == "mtr_count":
            _opt_field(
                schema,
                "zone_areas",
                _kv_selector({"select": {"options": area_opts}}),
                mapping_to_rows(opts.get("zone_areas")),
            )
        if adapter == "frigate_face":
            _opt_field(
                schema,
                "recognition_threshold",
                NumberSelector(NumberSelectorConfig(min=0.1, max=1.0, step=0.05, mode=NumberSelectorMode.BOX)),
                float(opts.get("recognition_threshold", 0.9)),
            )
        if adapter == "source_health":
            _opt_field(schema, "healthy_states", selector({"text": {"multiple": True}}), opts.get("healthy_states") or [])
            _opt_field(schema, "unhealthy_states", selector({"text": {"multiple": True}}), opts.get("unhealthy_states") or [])
        if adapter in ("gps_tracker", "frigate_events", "frigate_face"):
            _opt_field(
                schema,
                "expires_after_seconds",
                NumberSelector(NumberSelectorConfig(min=10, max=7200, step=10, mode=NumberSelectorMode.BOX, unit_of_measurement="s")),
                (existing or {}).get("expires_after_seconds"),
            )
        if self._selected_id:
            schema[vol.Optional("remove", default=False)] = bool
        return self.async_show_form(
            step_id="source_edit",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"detail": detail, "adapter": adapter},
        )

    async def async_step_advanced(
        self, user_input: dict[str, Any] | None = None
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
                self._draft = ConfigDraft(parsed)
                return await self.async_step_menu()

        display_cfg = _strip_sensitive_fields(self._draft.data)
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
            step_id="advanced",
            data_schema=schema,
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        placeholders = {
            "people": str(len(self._draft.person_ids())),
            "areas": str(len(self._draft.area_ids())),
            "cameras": str(len(self._draft.camera_ids())),
            "sources": str(len(self._draft.source_ids())),
            "detail": "",
        }
        if user_input is None:
            return self.async_show_form(
                step_id="save",
                data_schema=vol.Schema({}),
                description_placeholders=placeholders,
            )
        try:
            self._draft.validate()
        except (KeyError, TypeError, ValueError) as err:
            placeholders["detail"] = str(err)
            return self.async_show_form(
                step_id="save",
                data_schema=vol.Schema({}),
                errors={"base": "invalid_configuration"},
                description_placeholders=placeholders,
            )
        if self._reconfiguring:
            entry = self._get_reconfigure_entry()
            if (entry.data or {}).get(CONF_CONFIGURATION) == self._draft.data:
                return self.async_abort(reason="no_changes")
            return self.async_update_reload_and_abort(
                entry,
                data_updates={CONF_CONFIGURATION: self._draft.data},
            )
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Presence Engine",
            data={CONF_CONFIGURATION: self._draft.data},
        )

    def _nav_choices(self) -> list[dict[str, str]]:
        lang = str(getattr(getattr(self, "hass", None), "config", None) and getattr(self.hass.config, "language", "en") or "en")
        is_es = lang.lower().startswith("es")
        return [
            {"value": "__add__", "label": "Agregar nuevo" if is_es else "Add new"},
            {"value": "__back__", "label": "Volver al menú" if is_es else "Back to menu"},
        ]

    def _area_choices(self) -> list[dict[str, str]]:
        registry = ar.async_get(self.hass) if getattr(self, "hass", None) else None
        result: list[dict[str, str]] = []
        for aid in self._draft.area_ids():
            area_obj = registry.async_get_area(aid) if registry else None
            label = area_obj.name if area_obj else aid.replace("_", " ").title()
            result.append({"value": aid, "label": label})
        return result

    def _floor_choices(self) -> list[dict[str, str]]:
        values = {fid: fid.replace("_", " ").title() for fid in self._draft.floor_ids()}
        if getattr(self, "hass", None):
            try:
                for fl in fr.async_get(self.hass).floors.values():
                    values[fl.floor_id] = fl.name
            except Exception:  # noqa: BLE001
                pass
        return [{"value": k, "label": v} for k, v in sorted(values.items())]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> PresenceEngineOptionsFlow:
        return PresenceEngineOptionsFlow()


class PresenceEngineOptionsFlow(OptionsFlowWithReload):
    """Graphical runtime & engine-timing options flow."""

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options or {}
        defaults = EnginePolicies()
        timings = options.get("timings") if isinstance(options.get("timings"), dict) else options

        timings_schema = vol.Schema(
            {
                vol.Required(
                    CONF_BLE_DEBOUNCE,
                    default=float(timings.get(CONF_BLE_DEBOUNCE, defaults.ble_unknown_debounce_s)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=60, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
                vol.Required(
                    CONF_AWAY_GRACE,
                    default=float(timings.get(CONF_AWAY_GRACE, defaults.away_grace_ttl_s)),
                ): NumberSelector(
                    NumberSelectorConfig(min=15, max=600, step=15, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
                vol.Required(
                    CONF_VIRTUAL_HOLD,
                    default=float(timings.get(CONF_VIRTUAL_HOLD, defaults.virtual_hold_ttl_s)),
                ): NumberSelector(
                    NumberSelectorConfig(min=30, max=900, step=30, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
                vol.Required(
                    CONF_FACE_HOLD,
                    default=float(timings.get(CONF_FACE_HOLD, defaults.face_hold_s)),
                ): NumberSelector(
                    NumberSelectorConfig(min=10, max=300, step=5, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
                vol.Required(
                    CONF_HEALTH_DEBOUNCE,
                    default=float(timings.get(CONF_HEALTH_DEBOUNCE, defaults.source_health_debounce_s)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=120, step=5, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
            }
        )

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
                    NumberSelectorConfig(min=5, max=300, step=5, mode=NumberSelectorMode.BOX, unit_of_measurement="s")
                ),
                vol.Required("timings", default=dict): section(timings_schema, {"collapsed": True}),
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
