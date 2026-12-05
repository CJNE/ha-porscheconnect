"""Test departure timer (scheduled charging) entities."""

import copy
from unittest.mock import AsyncMock, patch

import pytest
from custom_components.porscheconnect.departures import build_departures_edit_command
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.time import DOMAIN as TIME_DOMAIN
from homeassistant.components.time import SERVICE_SET_VALUE
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TIME,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pyporscheconnectapi.remote_services import RemoteServiceStatus

from . import setup_mock_porscheconnect_config_entry

SCHEDULED_CHARGING = "switch.taycan_turbo_s_departure_1_scheduled_charging"
DEPARTURE = "switch.taycan_turbo_s_departure_1"
CHARGING_START = "time.taycan_turbo_s_departure_1_charging_start"
CHARGING_END = "time.taycan_turbo_s_departure_1_charging_end"

DEPARTURE_MANUAL = {
    "chargingOption": "MANUAL",
    "circle": {"location": {"latitude": 1.0, "longitude": 2.0}, "radius": 250},
    "id": 1,
    "isClimatizationEnabled": True,
    "isEnabled": True,
    "preferredChargingTimes": {"start": "23:00", "end": "01:00"},
    "repeatOn": ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"],
    "triggerDateTime": "2026-12-07T07:25:00",
    "triggerDateTimeWithOffset": "2026-12-07T07:25:00-05:00",
}


@pytest.fixture
def departures_vehicle(mock_connection):
    """Give the mock vehicle one departure with scheduled charging on."""
    mock_connection.data["DEPARTURES"] = {"list": [copy.deepcopy(DEPARTURE_MANUAL)]}
    return mock_connection


@pytest.fixture
def mock_send_command(departures_vehicle):
    """Accept DEPARTURES_EDIT and apply it to the vehicle data, like the API."""

    async def _send(payload):
        departures_vehicle.data["DEPARTURES"] = {
            "list": copy.deepcopy(payload["payload"]["list"])
        }
        return RemoteServiceStatus({"status": {"result": "PERFORMED"}})

    with patch(
        "pyporscheconnectapi.remote_services.RemoteServices._send_command",
        AsyncMock(side_effect=_send),
    ) as send:
        yield send


def _sent_departure(send: AsyncMock) -> dict:
    payload = send.await_args.args[0]
    assert payload["key"] == "DEPARTURES_EDIT"
    return payload["payload"]["list"][0]


def test_edit_command_matches_app_format() -> None:
    """Only the fields the My Porsche app sends are included."""
    command = build_departures_edit_command(
        [DEPARTURE_MANUAL | {"unexpectedField": 1}]
    )
    assert command["key"] == "DEPARTURES_EDIT"
    sent = command["payload"]["list"][0]
    assert set(sent) == {
        "id",
        "isEnabled",
        "triggerDateTimeWithOffset",
        "repeatOn",
        "chargingOption",
        "preferredChargingTimes",
        "circle",
        "isClimatizationEnabled",
    }
    assert sent["triggerDateTimeWithOffset"] == "2026-12-07T07:25:00-05:00"
    assert sent["circle"] == DEPARTURE_MANUAL["circle"]

    departure_off = {
        k: v for k, v in DEPARTURE_MANUAL.items() if k != "preferredChargingTimes"
    }
    sent = build_departures_edit_command([departure_off])["payload"]["list"][0]
    assert "preferredChargingTimes" not in sent


async def test_no_departure_entities_without_departures(
    hass: HomeAssistant, mock_connection
) -> None:
    """Vehicles without DEPARTURES get no departure entities."""
    await setup_mock_porscheconnect_config_entry(hass)
    assert hass.states.get(SCHEDULED_CHARGING) is None
    assert hass.states.get(CHARGING_START) is None


async def test_departure_states(hass: HomeAssistant, departures_vehicle) -> None:
    """Departure entities reflect the vehicle data."""
    await setup_mock_porscheconnect_config_entry(hass)

    state = hass.states.get(SCHEDULED_CHARGING)
    assert state.state == STATE_ON
    assert state.attributes["charging_start"] == "23:00"
    assert state.attributes["charging_end"] == "01:00"
    assert state.attributes["repeat_on"][0] == "monday"
    assert hass.states.get(DEPARTURE).state == STATE_ON
    assert hass.states.get(CHARGING_START).state == "23:00:00"
    assert hass.states.get(CHARGING_END).state == "01:00:00"


async def test_scheduled_charging_off_then_on(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Turning off clears the window; turning on restores the remembered one."""
    await setup_mock_porscheconnect_config_entry(hass)

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: SCHEDULED_CHARGING}, True
    )
    sent = _sent_departure(mock_send_command)
    assert sent["chargingOption"] == "OFF"
    assert "preferredChargingTimes" not in sent
    assert sent["isEnabled"] is True
    assert hass.states.get(SCHEDULED_CHARGING).state == STATE_OFF
    # The window is still shown while scheduled charging is off.
    assert hass.states.get(CHARGING_START).state == "23:00:00"

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: SCHEDULED_CHARGING}, True
    )
    sent = _sent_departure(mock_send_command)
    assert sent["chargingOption"] == "MANUAL"
    assert sent["preferredChargingTimes"] == {"start": "23:00", "end": "01:00"}
    assert hass.states.get(SCHEDULED_CHARGING).state == STATE_ON


async def test_set_time_while_scheduled_charging_on(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Changing the start time sends the new window to the vehicle."""
    await setup_mock_porscheconnect_config_entry(hass)

    await hass.services.async_call(
        TIME_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: CHARGING_START, ATTR_TIME: "22:30:00"},
        True,
    )
    sent = _sent_departure(mock_send_command)
    assert sent["preferredChargingTimes"] == {"start": "22:30", "end": "01:00"}
    assert sent["chargingOption"] == "MANUAL"
    assert hass.states.get(CHARGING_START).state == "22:30:00"


async def test_set_time_while_off_is_sent_on_turn_on(
    hass: HomeAssistant, departures_vehicle, mock_send_command: AsyncMock
) -> None:
    """A time set while charging is off is only sent when turned on."""
    departure = departures_vehicle.data["DEPARTURES"]["list"][0]
    departure["chargingOption"] = "OFF"
    del departure["preferredChargingTimes"]
    await setup_mock_porscheconnect_config_entry(hass)

    assert hass.states.get(SCHEDULED_CHARGING).state == STATE_OFF
    assert hass.states.get(CHARGING_START).state == "unknown"

    # Without a window, scheduled charging cannot be turned on.
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: SCHEDULED_CHARGING}, True
        )
    mock_send_command.assert_not_awaited()

    for entity_id, value in ((CHARGING_START, "00:15:00"), (CHARGING_END, "05:45:00")):
        await hass.services.async_call(
            TIME_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TIME: value},
            True,
        )
    mock_send_command.assert_not_awaited()
    assert hass.states.get(CHARGING_START).state == "00:15:00"

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: SCHEDULED_CHARGING}, True
    )
    sent = _sent_departure(mock_send_command)
    assert sent["chargingOption"] == "MANUAL"
    assert sent["preferredChargingTimes"] == {"start": "00:15", "end": "05:45"}


async def test_departure_switch(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """The departure switch toggles isEnabled and nothing else."""
    await setup_mock_porscheconnect_config_entry(hass)

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: DEPARTURE}, True
    )
    sent = _sent_departure(mock_send_command)
    assert sent["isEnabled"] is False
    assert sent["chargingOption"] == "MANUAL"
    assert sent["preferredChargingTimes"] == {"start": "23:00", "end": "01:00"}
    assert hass.states.get(DEPARTURE).state == STATE_OFF

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: DEPARTURE}, True
    )
    assert _sent_departure(mock_send_command)["isEnabled"] is True


async def test_rejected_command_raises(
    hass: HomeAssistant, departures_vehicle
) -> None:
    """A command the API does not perform surfaces as an error."""
    await setup_mock_porscheconnect_config_entry(hass)

    with (
        patch(
            "pyporscheconnectapi.remote_services.RemoteServices._send_command",
            AsyncMock(
                return_value=RemoteServiceStatus({"status": {"result": "REJECTED"}})
            ),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: SCHEDULED_CHARGING}, True
        )
    assert hass.states.get(SCHEDULED_CHARGING).state == STATE_ON


async def test_departure_climatisation_switch(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """The climatisation switch toggles isClimatizationEnabled only."""
    entity_id = "switch.taycan_turbo_s_departure_1_climatisation"
    await setup_mock_porscheconnect_config_entry(hass)
    assert hass.states.get(entity_id).state == STATE_ON

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, True
    )
    sent = _sent_departure(mock_send_command)
    assert sent["isClimatizationEnabled"] is False
    assert sent["isEnabled"] is True
    assert sent["chargingOption"] == "MANUAL"
    assert hass.states.get(entity_id).state == STATE_OFF

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, True
    )
    assert _sent_departure(mock_send_command)["isClimatizationEnabled"] is True
