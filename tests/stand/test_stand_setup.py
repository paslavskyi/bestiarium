"""The stand script sets up the test stand through the HA APIs, repeatably."""

# ruff: noqa: S101

import asyncio
import re
import shutil
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import dump
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.bestiarium_devices.const import DOMAIN as DEVICES
from custom_components.bestiarium_mock.const import DOMAIN as MOCK
from scripts.stand.dashboard import _power_flow_section
from scripts.stand.ha import Registry
from scripts.stand.layout import (
    CALM_HOME_W,
    CLIMATE,
    DASHBOARD,
    SCRIPT_PREFIX,
    STAND_ACS,
    STAND_DEVICES,
    UNIVERSAL_THERMOSTATS,
)
from scripts.stand.scenarios import scenario_scripts
from scripts.stand_setup import setup_stand

pytestmark = pytest.mark.usefixtures(
    "recorder_mock", "enable_custom_integrations", "socket_enabled"
)

DEV_CONFIG = Path(__file__).parents[2] / "config" / "configuration.yaml"
# An automation of an old test device: it no longer validates
BROKEN_AUTOMATION = {
    "id": "old_mock_click",
    "alias": "Turn off mock devices on click",
    "triggers": [
        {
            "trigger": "device",
            "device_id": "gone",
            "domain": "switch",
            "entity_id": "switch.mock_socket_3_switch",
            "type": "turned_on",
        }
    ],
    "actions": [],
}
# A broken automation of something else: the stand script leaves it alone
FOREIGN_AUTOMATION = {
    **BROKEN_AUTOMATION,
    "id": "kitchen_click",
    "alias": "Kitchen light on click",
    "triggers": [
        {**BROKEN_AUTOMATION["triggers"][0], "entity_id": "switch.kitchen_light"}
    ],
}
MODE_ON_OLD_GRID_ID = {
    "options": [{"name": "Grid on"}],
    "ac_load_limits": {
        "ac_power_sensor": "sensor.mock_grid_grid_power",
        "ac_load_limit_w": 5000,
        "ac_yellow_zone_percent": 75,
        "ac_red_zone_percent": 90,
        "ac_overload_recovery_seconds": 30,
    },
}


async def _dev_ha(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, config_dir: Path
) -> str:
    """Run HA on the development configuration; return its URL."""
    hass.config.config_dir = str(config_dir)
    shutil.copy(DEV_CONFIG, config_dir / "configuration.yaml")
    automations = [BROKEN_AUTOMATION, FOREIGN_AUTOMATION]
    (config_dir / "automations.yaml").write_text(dump(automations))
    (config_dir / "scripts.yaml").write_text("")
    for component in ("api", "websocket_api", "config", "lovelace", "script"):
        assert await async_setup_component(hass, component, {})
    assert await async_setup_component(hass, "automation", {"automation": automations})
    client = await hass_client()
    return str(client.make_url("")).rstrip("/")


async def _rename_a_test_device(hass: HomeAssistant, url: str, token: str) -> None:
    """Rename the boiler and move it to an area, as on the owner's stand."""
    await setup_stand(url, token)
    devices = dr.async_get(hass)
    boiler = devices.async_get_device_by_identifier(
        (MOCK, "mock_boiler"), hass.config_entries.async_entries(MOCK)[0].entry_id
    )
    kitchen = ar.async_get(hass).async_create("Kitchen")
    devices.async_update_device(
        boiler.id, name_by_user="Mock Boiler 1", area_id=kitchen.id
    )
    entities = er.async_get(hass)
    power = entities.async_get_entity_id("sensor", MOCK, "mock_boiler_power")
    entities.async_update_entity(power, new_entity_id="sensor.none_power")
    await hass.async_block_till_done()


def _device_name(hass: HomeAssistant, mock_id: str) -> str:
    device = dr.async_get(hass).async_get_device_by_identifier(
        (MOCK, f"mock_{mock_id}"), hass.config_entries.async_entries(MOCK)[0].entry_id
    )
    return device.name


def _zone_states(hass: HomeAssistant) -> set[str]:
    entities = er.async_get(hass)
    return {
        hass.states.get(
            entities.async_get_entity_id(
                "binary_sensor", "bestiarium_mode", f"power_load_{zone}"
            )
        ).state
        for zone in ("green", "yellow", "red", "overload")
    }


async def test_stand_setup_is_repeatable(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """Twice in a row: the same entries, scripts, entity_ids and dashboard."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    await _rename_a_test_device(hass, url, hass_access_token)

    await setup_stand(url, hass_access_token)
    await hass.async_block_till_done()

    assert [entry.title for entry in hass.config_entries.async_entries(DEVICES)] == [
        _device_name(hass, device.mock_id) for device in STAND_DEVICES
    ]
    climate = hass.config_entries.async_entries("bestiarium_climate")
    assert len(climate) == 1
    # DEV-019: the universal thermostats and the air conditioner thermostat
    assert {sub.subentry_type for sub in climate[0].subentries.values()} == {
        "universal_thermostat",
        "ac_thermostat",
    }
    assert len(climate[0].subentries) == len(STAND_ACS) + len(UNIVERSAL_THERMOSTATS) + 1
    entities = er.async_get(hass)
    assert climate[0].options["off_interval_seconds"] == 60  # noqa: PLR2004
    # The heater on its socket; Stand AC 1-3 and the cloud AC each on a
    # template switch over its IR scripts; each read by its socket's power
    universal = {
        subentry.title: subentry.data
        for subentry in climate[0].subentries.values()
        if subentry.subentry_type == "universal_thermostat"
    }
    assert universal["Stand heater"]["target_switch"] == "switch.mock_heater"
    assert universal["Stand heater"]["power_entity"] == "sensor.mock_heater_power"
    templates = {
        entry.title: entry for entry in hass.config_entries.async_entries("template")
    }
    assert list(templates) == [
        *(f"{name} switch" for name, _, _ in STAND_ACS),
        "Stand cloud AC switch",
    ]
    for name, socket in (
        *((n, ac) for n, _, ac in STAND_ACS),
        ("Stand cloud AC", "ac_4"),
    ):
        template = templates[f"{name} switch"]
        assert universal[name]["power_entity"] == f"sensor.mock_{socket}_power"
        assert entities.async_get(universal[name]["target_switch"]).config_entry_id == (
            template.entry_id
        )
        assert template.options["turn_on"] == [
            {"action": f"script.{SCRIPT_PREFIX}ir_{socket}_on"}
        ]
    # DEV-012: the stand's Hisense on its mock emitter; DEV-013: a second one,
    # once, under the air conditioner thermostat
    (ir_entry,) = hass.config_entries.async_entries("bestiarium_ir")
    assert [
        (subentry.title, dict(subentry.data))
        for subentry in ir_entry.subentries.values()
    ] == [
        ("Stand Hisense", {"emitter": "infrared.mock_hisense_emitter"}),
        ("Stand Hisense 2", {"emitter": "infrared.mock_hisense_2_emitter"}),
    ]
    (ac,) = (
        subentry.data
        for subentry in climate[0].subentries.values()
        if subentry.subentry_type == "ac_thermostat"
    )
    hisense_2 = entities.async_get(ac["air_conditioner"])
    assert (hisense_2.platform, hisense_2.config_subentry_id) == (
        "bestiarium_ir",
        next(
            sub.subentry_id
            for sub in ir_entry.subentries.values()
            if sub.title == "Stand Hisense 2"
        ),
    )
    assert ac["power_entity"] == "sensor.mock_hisense_2_power_power"
    assert ac["temperature_sensor"] == "sensor.mock_thermo_6_temperature"
    assert ac["setpoint_margin"] == 1.0
    assert entities.async_get(ac["power_socket"]).unique_id.endswith("_allowed")
    assert len(hass.config_entries.async_entries("bestiarium_mode")) == 1
    assert len(hass.config_entries.async_entries("bestiarium_mock")) == 1
    assert DASHBOARD in hass.data["lovelace"].dashboards
    assert _zone_states(hass) <= {"on", "off"}


async def test_existing_mode_follows_the_renamed_grid(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """A Mode on the old grid entity_id watches the renamed one; zones work."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    mode = MockConfigEntry(
        domain="bestiarium_mode", unique_id="bestiarium_mode", data=MODE_ON_OLD_GRID_ID
    )
    mode.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mode.entry_id)

    await setup_stand(url, hass_access_token)
    await hass.async_block_till_done()

    limits = mode.data["ac_load_limits"]
    assert limits["ac_power_sensor"] == "sensor.mock_grid_power"
    assert (
        limits["ac_load_limit_w"]
        == MODE_ON_OLD_GRID_ID["ac_load_limits"]["ac_load_limit_w"]
    )
    assert _zone_states(hass) <= {"on", "off"}
    # Its modes stay; the Night the scenarios select is added
    assert [o["name"] for o in mode.data["options"]] == ["Grid on", "Night"]


async def test_only_stand_things_are_removed(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """Entries and automations that are not the stand's stay."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    standalone = MockConfigEntry(domain=DEVICES, title="Standalone floor", data={})
    retired = MockConfigEntry(domain=DEVICES, title="Mock Kettle", data={})
    own_climate = MockConfigEntry(
        domain="bestiarium_climate", title="Bestiarium Climate", data={}
    )
    for entry in (standalone, retired, own_climate):
        entry.add_to_hass(hass)

    await setup_stand(url, hass_access_token)
    await hass.async_block_till_done()

    assert hass.config_entries.async_get_entry(standalone.entry_id)
    assert hass.config_entries.async_get_entry(retired.entry_id) is None
    assert hass.config_entries.async_get_entry(own_climate.entry_id)
    assert hass.states.get("automation.kitchen_light_on_click")
    assert "kitchen_click" in (tmp_path / "automations.yaml").read_text()


async def test_scenario_scripts_are_loaded(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """With the development configuration, the scenario buttons have scripts."""
    url = await _dev_ha(hass, hass_client, tmp_path)

    await setup_stand(url, hass_access_token)

    for name in ("reset", "night_case", "red_zone_dead_socket", "slow_cloud"):
        assert hass.states.get(f"script.{SCRIPT_PREFIX}{name}")


async def test_scenario_scripts_wait_for_their_reload(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """HA reloads the written scripts in the background: a slow reload is awaited."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    reload = hass.services.async_services_for_domain("script")["reload"]

    async def slow_reload(call: ServiceCall) -> None:
        await asyncio.sleep(0.5)
        await reload.job.target(call)

    hass.services.async_register("script", "reload", slow_reload, reload.schema)

    await setup_stand(url, hass_access_token)

    assert hass.states.get(f"script.{SCRIPT_PREFIX}reset")


async def test_test_entities_are_named_from_their_unique_id(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """A renamed test device gets back its name and `<domain>.<unique_id>` ids."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    await _rename_a_test_device(hass, url, hass_access_token)

    await setup_stand(url, hass_access_token)
    await hass.async_block_till_done()

    for entity in er.async_get(hass).entities.values():
        if entity.platform == MOCK:
            assert entity.entity_id == f"{entity.domain}.{entity.unique_id}"
    boiler = dr.async_get(hass).async_get_device_by_identifier(
        (MOCK, "mock_boiler"), hass.config_entries.async_entries(MOCK)[0].entry_id
    )
    assert boiler.name_by_user is None
    assert boiler.area_id is None


async def test_broken_automation_is_removed(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_access_token: str,
    tmp_path: Path,
) -> None:
    """An automation of old test devices that no longer loads is removed."""
    url = await _dev_ha(hass, hass_client, tmp_path)
    assert hass.states.get("automation.turn_off_mock_devices_on_click").state == (
        "unavailable"
    )

    await setup_stand(url, hass_access_token)
    await hass.async_block_till_done()

    assert hass.states.get("automation.turn_off_mock_devices_on_click") is None
    assert "old_mock_click" not in (tmp_path / "automations.yaml").read_text()


class _Registry:
    """The stand's registry with every mock entity named by its unique_id."""

    entities: list = []  # noqa: RUF012

    def mock(self, domain: str, unique_id: str) -> str:
        return f"{domain}.{unique_id}"

    def entity_id(self, domain: str, _platform: str, unique_id: str) -> str:
        return f"{domain}.{unique_id}"

    def stand_climate(self) -> list:
        return [
            *({"entity_id": f"climate.stand_ac_{n}"} for n in (1, 2, 3)),
            {"entity_id": "climate.stand_heater"},
            {"entity_id": "climate.stand_cloud_ac"},
            {"entity_id": "climate.stand_ac_thermostat"},
            {"entity_id": "select.stand_ac_thermostat_auto_mode"},
            {"entity_id": "number.stand_capacity"},
        ]

    def thermostat(self, name: str) -> str:
        return f"climate.{name.lower().replace(' ', '_')}"

    def mock_device(self, mock_id: str) -> dict:
        return {"id": mock_id}

    def ir_entity(self, name: str, domain: str) -> str:
        slug = name.lower().replace(" ", "_")
        return f"{domain}.{slug}_display" if domain == "switch" else f"{domain}.{slug}"

    def control(self, device_id: str, key: str) -> str:
        return f"switch.{device_id}_{key}"

    def control_state(self, _thermostat: str) -> str:
        return "sensor.stand_ac_1_control_state"


def test_reset_leaves_always_on_devices_on() -> None:
    """The reset turns the cooker and fridge on, so the queue starts at once."""
    reset = scenario_scripts(_Registry())["reset"]["sequence"]
    switched: dict[str, set[str]] = {}
    for step in reset:
        if step.get("action", "").startswith("switch."):
            switched.setdefault(step["action"], set()).update(
                step["target"]["entity_id"]
            )
    # The sockets: not the relays of the stand's home power (DEV-014)
    sockets = {
        e
        for e in switched["switch.turn_on"]
        if e.startswith("switch.mock_") and not e.startswith("switch.mock_home_power_")
    }
    assert sockets == {
        "switch.mock_cooker",
        "switch.mock_fridge",
        *(f"switch.mock_{ac}" for _, _, ac in STAND_ACS),
        "switch.mock_ac_4",
        "switch.mock_hisense_power",
        "switch.mock_hisense_2_power",
    }
    assert "switch.mock_fridge" not in switched["switch.turn_off"]


def test_stand_climate_is_only_the_stand_entry() -> None:
    """The reset and the dashboard touch the stand's climate entry, no other."""
    reg = Registry(
        devices=[
            {"name": STAND_ACS[0][0], "config_entries": ["stand"]},
            {"name": "Living room", "config_entries": ["home"]},
        ],
        entities=[
            {"platform": CLIMATE, "config_entry_id": "stand", "entity_id": "climate.a"},
            {"platform": CLIMATE, "config_entry_id": "home", "entity_id": "climate.b"},
        ],
    )

    assert [e["entity_id"] for e in reg.stand_climate()] == ["climate.a"]


def test_a_dead_ir_leaves_the_power_working() -> None:
    """Review 20, C7: the dead IR is its own knob, not the AC socket's profile."""
    scripts = scenario_scripts(_Registry())
    dead = scripts["thermostats_dead_switch"]["sequence"]
    assert {
        "action": "switch.turn_on",
        "target": {"entity_id": "switch.mock_ac_1_ir_lost"},
    } in dead
    assert all(
        step.get("target", {}).get("entity_id") != "select.mock_ac_1_fault_profile"
        for step in dead
    )
    assert scripts["ir_ac_1_on"]["sequence"][0] == {
        "condition": "state",
        "entity_id": "switch.mock_ac_1_ir_lost",
        "state": "off",
    }


def test_a_hung_ir_waits_for_its_knob() -> None:
    """Review 22, D3: the "on" of a hung IR does not end while its knob is on."""
    scripts = scenario_scripts(_Registry())
    assert {
        "action": "switch.turn_on",
        "target": {"entity_id": "switch.mock_ac_3_ir_hangs"},
    } in scripts["thermostats_hung_command"]["sequence"]
    assert scripts["ir_ac_1_on"]["sequence"][1] == {
        "wait_template": "{{ is_state('switch.mock_ac_1_ir_hangs', 'off') }}"
    }
    assert all(
        "wait_template" not in step for step in scripts["ir_ac_1_off"]["sequence"]
    )


def test_a_fault_scenario_shows_its_fault_first() -> None:
    """Review 24, E7: the faulty AC's room the coldest, the stand's loads waiting."""
    scripts = scenario_scripts(_Registry())
    loads = [
        "switch.commode_socket_allowed",
        "switch.bedside_socket_allowed",
        "switch.boiler_allowed",
        "switch.slow_cloud_socket_allowed",
        "switch.tuya_socket_allowed",
        "switch.night_light_allowed",
        "switch.dead_socket_allowed",
    ]
    for name, ac in (
        ("thermostats_dead_switch", 1),
        ("thermostats_hung_command", 3),
        ("thermostats_no_temperature", 2),
    ):
        sequence = scripts[name]["sequence"]
        assert {"action": "switch.turn_off", "target": {"entity_id": loads}} in sequence
        rooms = {
            s["target"]["entity_id"]: s["data"]["value"]
            for s in sequence
            if s.get("action") == "number.set_value"
            and "thermo" in s["target"]["entity_id"]
        }
        assert rooms == {
            f"number.mock_thermo_{n}_mock_temperature": 15 if n == ac else 21
            for n in (1, 2, 3)
        }
    # Review 30, F1: the reset allows them again, a restart of HA in between too
    reset = scripts["reset"]["sequence"]
    assert {"action": "switch.turn_on", "target": {"entity_id": loads}} in reset
    assert not [s for s in reset if s.get("action", "").startswith("scene.")]


def test_the_stepwise_off_has_its_scenarios() -> None:
    """DEV-010: the reset gives the ACs their power back; the stuck AC loses its IR."""
    scripts = scenario_scripts(_Registry())
    # DEV-013: and the air conditioner thermostat's socket
    sockets = [
        *(f"switch.{ac}_allowed" for _, _, ac in STAND_ACS),
        "switch.hisense_2_power_allowed",
    ]
    assert {
        "action": "switch.turn_on",
        "target": {"entity_id": sockets},
    } in scripts["reset"]["sequence"]
    lost = {
        "action": "switch.turn_on",
        "target": {"entity_id": "switch.mock_ac_1_ir_lost"},
    }
    assert lost in scripts["climate_stuck_on"]["sequence"]
    assert lost in scripts["climate_bypass_on_pause"]["sequence"]
    # Review 06, R3: only AC 1 heats, capacity 1; the cooker holds red
    bypass = scripts["climate_bypass_on_pause"]["sequence"]
    assert {
        "action": "number.set_value",
        "target": {"entity_id": ["number.stand_capacity"]},
        "data": {"value": 1},
    } in bypass
    assert {
        "wait_template": (
            "{{ is_state('sensor.stand_ac_1_control_state', 'unresponsive') }}"
        ),
        "timeout": {"minutes": 5},
        "continue_on_timeout": False,
    } in bypass
    red = scripts["climate_red_entry"]["sequence"]
    assert red[3]["target"]["entity_id"] == "number.mock_cooker_mock_power"
    assert {"delay": {"seconds": 60}} in red


async def test_the_switch_glitch_picks_the_ac_that_draws_power(
    hass: HomeAssistant,
) -> None:
    """SRC-142: by the power its thermostat reads: AC 1 knob at 1200, socket off."""
    scripts = scenario_scripts(_Registry())
    (variables,) = [
        s for s in scripts["climate_switch_glitch"]["sequence"] if "variables" in s
    ]
    hass.states.async_set("number.mock_ac_1_mock_power", "1200.0")
    hass.states.async_set("sensor.mock_ac_1_power", "0")
    hass.states.async_set("sensor.mock_ac_2_power", "1200")
    ac = Template(variables["variables"]["ac"], hass).async_render()
    assert ac == "number.mock_ac_2_mock_power"

    hass.states.async_set("sensor.mock_ac_2_power", "5")
    assert Template(variables["variables"]["ac"], hass).async_render() == ""


@pytest.mark.parametrize(("grid", "stops"), [(1500, False), (5000, True)])
async def test_a_load_out_of_the_cookers_reach_stops(
    hass: HomeAssistant, grid: int, *, stops: bool
) -> None:
    """Review 39: green needs the cooker below its minimum: the script stops."""
    variables, check, set_value = scenario_scripts(_Registry())["load_green"][
        "sequence"
    ]
    hass.states.async_set("sensor.mock_grid_power", str(grid))
    hass.states.async_set("sensor.mock_cooker_power", "1000")
    hass.states.async_set(
        "number.mock_cooker_mock_power", "1000", {"min": 400, "max": 5500}
    )
    cooker = Template(variables["variables"]["cooker"], hass).async_render()
    out = Template(check["if"][0]["value_template"], hass).async_render(
        {"cooker": cooker}
    )
    assert out is stops
    assert check["then"][0]["error"]
    assert set_value["data"]["value"] == "{{ cooker }}"


def _modes(sequence: list[dict]) -> dict[str, set[str]]:
    """Return the climate entities each hvac mode of a sequence is set on."""
    modes: dict[str, set[str]] = {}
    for step in sequence:
        if step.get("action") == "climate.set_hvac_mode":
            entities = step["target"]["entity_id"]
            modes.setdefault(step["data"]["hvac_mode"], set()).update(
                [entities] if isinstance(entities, str) else entities
            )
    return modes


def test_the_universal_thermostats_have_their_scenarios() -> None:
    """DEV-011: scenarios 1, 2, 9, 10; the reset turns the new ones off too."""
    scripts = scenario_scripts(_Registry())
    assert {
        "universal_auto",
        "universal_manual",
        "manual_red",
        "manual_on_in_red",
        "climate_coexistence",
        "cloud_ac_universal",
    } <= set(scripts)
    reset = scripts["reset"]["sequence"]
    assert {"climate.stand_heater", "climate.stand_cloud_ac"} <= _modes(reset)["off"]
    assert scripts["ir_ac_4_on"]["sequence"][0] == {
        "condition": "state",
        "entity_id": "switch.mock_ac_4_ir_lost",
        "state": "off",
    }
    assert _modes(scripts["universal_manual"]["sequence"])["heat"] == {
        "climate.stand_heater"
    }
    assert _modes(scripts["cloud_ac_universal"]["sequence"])["auto"] == {
        "climate.stand_cloud_ac"
    }
    coexistence = _modes(scripts["climate_coexistence"]["sequence"])
    assert coexistence == {
        "auto": {"climate.stand_ac_1", "climate.stand_ac_2", "climate.stand_heater"}
    }


def test_the_queue_scenarios_heat_stand_ac_1_to_3_in_auto() -> None:
    """DEV-019: Stand AC 1-3 are universal: their scenarios heat them in auto."""
    scripts = scenario_scripts(_Registry())
    for name in ("climate_zones", "climate_rotation", "thermostats_dead_switch"):
        assert _modes(scripts[name]["sequence"]) == {
            "auto": {f"climate.stand_ac_{n}" for n in (1, 2, 3)}
        }


def test_the_hisense_has_its_scenarios() -> None:
    """DEV-012: scenarios 5 and 6; the reset turns the Hisense off, display on."""
    scripts = scenario_scripts(_Registry())
    reset = scripts["reset"]["sequence"]
    assert "climate.stand_hisense" in _modes(reset)["off"]
    off = _modes(reset)["off"]
    assert {"switch.mock_hisense_ir_lost", "switch.mock_hisense_ignores_off"} <= {
        entity
        for step in reset
        if step.get("action") == "switch.turn_off"
        for entity in step["target"]["entity_id"]
    }
    # The display on while the Hisense may still run (a frame then), before
    # it goes off: the stand's display and HA's assumed one agree
    display_on = next(
        n
        for n, step in enumerate(reset)
        if step
        == {
            "action": "switch.turn_on",
            "target": {"entity_id": "switch.stand_hisense_display"},
        }
    )
    hisense_off = next(
        n
        for n, step in enumerate(reset)
        if step.get("target", {}).get("entity_id") == "climate.stand_hisense"
    )
    assert display_on < hisense_off
    assert "climate.stand_hisense" in off

    manual = scripts["hisense_manual_modes"]["sequence"]
    commands = [
        (step["action"], step["data"])
        for step in manual
        if step.get("target", {}).get("entity_id") == "climate.stand_hisense"
    ]
    assert commands == [
        ("climate.set_temperature", {"temperature": 24, "hvac_mode": "heat"}),
        ("climate.set_temperature", {"temperature": 22, "hvac_mode": "cool"}),
        ("climate.set_hvac_mode", {"hvac_mode": "dry"}),
        ("climate.set_hvac_mode", {"hvac_mode": "fan_only"}),
        ("climate.set_fan_mode", {"fan_mode": "high"}),
        ("climate.set_hvac_mode", {"hvac_mode": "off"}),
    ]
    # Each step waits longer than the 3 s pause between frames
    assert all(
        step["delay"]["seconds"] > 3  # noqa: PLR2004
        for step in manual
        if "delay" in step
    )

    display = scripts["hisense_display"]["sequence"]
    assert {
        "action": "switch.turn_off",
        "target": {"entity_id": "switch.stand_hisense_display"},
    } in display
    assert display[-1] == {
        "action": "climate.set_hvac_mode",
        "target": {"entity_id": "climate.stand_hisense"},
        "data": {"hvac_mode": "off"},
    }


def _targets(sequence: list[dict], action: str) -> set[str]:
    """Return the entities an action of a sequence targets."""
    found: set[str] = set()
    for step in sequence:
        if step.get("action") == action:
            entities = step["target"]["entity_id"]
            found.update([entities] if isinstance(entities, str) else entities)
    return found


AC = "climate.stand_ac_thermostat"
HISENSE_2 = "climate.stand_hisense_2"


def test_the_ac_thermostat_has_its_scenarios() -> None:
    """DEV-013: scenarios 3, 4, 7, 8; the reset turns it off and its knobs back."""
    scripts = scenario_scripts(_Registry())
    assert {
        "ac_auto",
        "ac_idle",
        "ac_auto_cool",
        "ac_stepwise",
        "ac_off_against",
        "ac_remote",
        "ac_manual_alone",
    } <= set(scripts)
    reset = scripts["reset"]["sequence"]
    assert {AC, HISENSE_2, "climate.stand_hisense"} <= _modes(reset)["off"]
    assert {
        "switch.mock_hisense_2_ir_lost",
        "switch.mock_hisense_2_ignores_off",
    } <= _targets(reset, "switch.turn_off")
    assert {
        "step": "select.stand_ac_thermostat_auto_mode",
        "option": "heating",
    } in [
        {"step": step["target"]["entity_id"], "option": step["data"]["option"]}
        for step in reset
        if step.get("action") == "select.select_option"
    ]
    # The socket the stepwise "off" of scenario 7 cut is allowed again
    assert "switch.hisense_2_power_allowed" in _targets(reset, "switch.turn_on")
    assert "number.mock_hisense_2_sensor_offset" in _targets(reset, "number.set_value")
    assert "number.mock_thermo_6_mock_temperature" in _targets(
        reset, "number.set_value"
    )

    assert _modes(scripts["ac_auto"]["sequence"]) == {"auto": {AC}}
    assert "number.mock_hisense_2_sensor_offset" in _targets(
        scripts["ac_idle"]["sequence"], "number.set_value"
    )
    assert "select.stand_ac_thermostat_auto_mode" in _targets(
        scripts["ac_auto_cool"]["sequence"], "select.select_option"
    )
    assert "switch.mock_hisense_2_ignores_off" in _targets(
        scripts["ac_stepwise"]["sequence"], "switch.turn_on"
    )
    # Past the thermostat: the Hisense itself, as from its card
    assert HISENSE_2 in _targets(
        scripts["ac_off_against"]["sequence"], "climate.set_temperature"
    )
    remote = scripts["ac_remote"]["sequence"]
    assert "button.mock_hisense_2_remote_off" in _targets(remote, "button.press")
    assert HISENSE_2 in _targets(remote, "climate.set_temperature")
    assert _modes(scripts["ac_manual_alone"]["sequence"]) == {"heat": {AC}}


def test_hisense_scenarios_drive_only_the_first_hisense() -> None:
    """Scenarios 5 and 6 are the first Hisense's: the second has a thermostat."""
    scripts = scenario_scripts(_Registry())
    for name in ("hisense_manual_modes", "hisense_display"):
        assert HISENSE_2 not in str(scripts[name]["sequence"])


POWER_SCENARIOS = {
    "power_normal",
    "power_normal_charging",
    "power_powerful",
    "power_solar_charging",
    "power_autonomous",
    "power_outage",
    "power_outage_sensor_lags",
    "power_no_data",
}


def _numbers(sequence: list[dict]) -> dict[str, float]:
    """Return the value each number of a sequence is set to."""
    return {
        step["target"]["entity_id"]: step["data"]["value"]
        for step in sequence
        if step.get("action") == "number.set_value"
        and isinstance(step["target"]["entity_id"], str)
    }


def test_the_power_flow_card_has_its_scenarios() -> None:
    """DEV-014, DEV-018: the card's scenarios; the reset brings a calm home back."""
    scripts = scenario_scripts(_Registry())
    assert set(scripts) >= POWER_SCENARIOS
    relays = {
        "switch.mock_home_power_grid_home",
        "switch.mock_home_power_inverter_home",
        "switch.mock_home_power_grid_inverter",
        "switch.mock_home_power_grid_present",
    }
    reset = scripts["reset"]["sequence"]
    assert relays <= _targets(reset, "switch.turn_on")
    assert _numbers(reset)["number.mock_home_power_battery_flow"] == 0
    assert _numbers(reset)["number.mock_home_power_battery_charge"] == 91  # noqa: PLR2004
    # DEV-018-06, 2: the grid feeds the stand's home only, the inverter idle
    assert _numbers(reset)["number.mock_home_power_grid_power"] == CALM_HOME_W

    # DEV-018: the home on the grid; the inverter gives to it or charges from it
    exporting = _numbers(scripts["power_normal"]["sequence"])
    assert exporting["number.mock_home_power_grid_power"] < 0
    # Well above the stand's home (about 500 W): the rest goes to the inverter
    charging_from_grid = _numbers(scripts["power_normal_charging"]["sequence"])
    assert charging_from_grid["number.mock_home_power_grid_power"] > 1500  # noqa: PLR2004
    for name in ("power_normal", "power_normal_charging"):
        assert not _targets(scripts[name]["sequence"], "switch.turn_off")
    powerful = scripts["power_powerful"]["sequence"]
    assert _targets(powerful, "switch.turn_off") == {
        "switch.mock_home_power_grid_inverter"
    }
    off_the_grid = {
        "switch.mock_home_power_grid_home",
        "switch.mock_home_power_grid_inverter",
    }
    for name in ("power_autonomous", "power_solar_charging"):
        sequence = scripts[name]["sequence"]
        assert _targets(sequence, "switch.turn_off") == off_the_grid
        assert "switch.mock_home_power_inverter_home" in _targets(
            sequence, "switch.turn_on"
        )

    outage = scripts["power_outage"]["sequence"]
    # The grid's relay stays on: the ATS goes over by itself (criterion 6)
    assert _targets(outage, "switch.turn_off") == {
        "switch.mock_home_power_grid_present"
    }
    # The review's exception (DEV-014-03, 1): the sensor has not seen it yet
    lags = scripts["power_outage_sensor_lags"]["sequence"]
    assert "switch.mock_home_power_grid_present" in _targets(lags, "switch.turn_off")
    assert _numbers(lags)["number.mock_home_power_battery_flow"] == 0
    assert _numbers(lags)["number.mock_home_power_sun_power"] == 0
    charging = _numbers(scripts["power_solar_charging"]["sequence"])
    assert charging["number.mock_home_power_battery_flow"] < 0
    no_data = scripts["power_no_data"]["sequence"]
    assert {
        "entity_id": "select.mock_grid_reading_profile",
        "option": "no_data",
    } in [
        {"entity_id": step["target"]["entity_id"], "option": step["data"]["option"]}
        for step in no_data
        if step.get("action") == "select.select_option"
    ]


def test_the_stand_dashboard_has_the_power_flow_card() -> None:
    """The card reads the stand's home power; the home is the stand's grid."""
    section = _power_flow_section(_Registry())
    card = section["cards"][0]
    assert card["type"] == "custom:bestiarium-power-flow-card"
    assert card["entities"]["home_power"] == "sensor.mock_grid_power"
    assert card["entities"]["mode"] == "select.mock_home_power_mode"
    # DEV-018, criterion 8: the grid's relay, switched by its tile
    relay = "switch.mock_home_power_grid_home"
    assert card["entities"]["grid_home_relay"] == relay
    assert relay in [tile.get("entity") for tile in section["cards"]]
    # Every entity the card reads, by the keys of the card's defaults
    model = (
        Path(__file__).parents[2]
        / "custom_components/bestiarium_mode/frontend/power-flow-model.js"
    ).read_text(encoding="utf-8")
    defaults = model.split("export const DEFAULTS = {")[1].split("};")[0]
    assert set(card["entities"]) == set(
        re.findall(r'^\s+(\w+): "', defaults, re.MULTILINE)
    )


def test_the_shedding_scenarios_keep_the_grid_reading_period() -> None:
    """DEV-025: the reset sets the period to 0; the two scenarios keep the tester's."""
    scripts = scenario_scripts(_Registry())
    knob = "number.mock_grid_reading_period"
    to_zero = {
        "action": "number.set_value",
        "target": {"entity_id": knob},
        "data": {"value": 0},
    }
    assert to_zero in scripts["reset"]["sequence"]
    for name in ("spike_first_queue_enough", "red_skips_idle"):
        sequence = scripts[name]["sequence"]
        assert sequence[0] == {
            "variables": {"period": f"{{{{ states('{knob}') | int(0) }}}}"}
        }
        assert sequence[1] == {"action": "script.bestiarium_stand_reset"}
        assert {
            "action": "number.set_value",
            "target": {"entity_id": knob},
            "data": {"value": "{{ period }}"},
        } in sequence


def test_the_soft_overload_is_off_after_the_reset() -> None:
    """DEV-025 part B: the reset turns the switch off; its scenarios turn it on."""
    scripts = scenario_scripts(_Registry())
    switch = {"entity_id": "switch.soft_overload"}
    assert {"action": "switch.turn_off", "target": switch} in scripts["reset"][
        "sequence"
    ]
    every_second = {
        "action": "number.set_value",
        "target": {"entity_id": "number.mock_grid_reading_period"},
        "data": {"value": 1},
    }
    for name in ("soft_spike", "soft_over_110"):
        sequence = scripts[name]["sequence"]
        assert sequence[0] == {"action": "script.bestiarium_stand_reset"}
        assert every_second in sequence
        assert {"action": "switch.turn_on", "target": switch} in sequence
