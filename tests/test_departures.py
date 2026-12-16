"""Test departure timers: the departure sensor and the departure services."""

import asyncio
import copy
from unittest.mock import AsyncMock, patch

import pytest
from custom_components.porscheconnect.const import DOMAIN
from custom_components.porscheconnect.departures import build_departures_edit_command
from custom_components.porscheconnect.services import (
    SERVICE_REMOVE_DEPARTURE,
    SERVICE_SET_DEPARTURE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pyporscheconnectapi.remote_services import RemoteServiceStatus

from . import setup_mock_porscheconnect_config_entry
from .test_services import get_device_id

SENSOR_1 = "sensor.taycan_turbo_s_departure_1"
SENSOR_2 = "sensor.taycan_turbo_s_departure_2"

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
    """Give the mock vehicle one departure with preferred charging times."""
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


def _sent_list(send: AsyncMock) -> list[dict]:
    payload = send.await_args.args[0]
    assert payload["key"] == "DEPARTURES_EDIT"
    return payload["payload"]["list"]


async def _set_departure(hass: HomeAssistant, **data) -> dict:
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_DEPARTURE,
        {"vehicle": get_device_id(hass), **data},
        blocking=True,
        return_response=True,
    )


def test_edit_command_matches_app_format() -> None:
    """Only the fields the My Porsche app sends are included."""
    command = build_departures_edit_command([DEPARTURE_MANUAL | {"unexpectedField": 1}])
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


async def test_no_departure_sensor_without_departures(
    hass: HomeAssistant, mock_connection
) -> None:
    """Vehicles without DEPARTURES get no departure sensors."""
    await setup_mock_porscheconnect_config_entry(hass)
    assert hass.states.get(SENSOR_1) is None


async def test_departure_sensor(hass: HomeAssistant, departures_vehicle) -> None:
    """The sensor shows the departure time, with the settings as attributes."""
    await setup_mock_porscheconnect_config_entry(hass)

    state = hass.states.get(SENSOR_1)
    assert state.state == "2026-12-07T12:25:00+00:00"
    assert state.attributes["device_class"] == "timestamp"
    assert state.attributes["departure_id"] == 1
    assert state.attributes["enabled"] is True
    assert state.attributes["repeat_on"][0] == "monday"
    assert state.attributes["charging"] == "preferred_times"
    assert state.attributes["charging_start"] == "23:00"
    assert state.attributes["charging_end"] == "01:00"
    assert state.attributes["climatisation"] is True


async def test_change_one_field_keeps_others(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Fields that are left out keep their current value."""
    await setup_mock_porscheconnect_config_entry(hass)

    result = await _set_departure(hass, departure_id=1, climatisation=False)
    assert result == {"departure_id": 1}

    [sent] = _sent_list(mock_send_command)
    assert sent["isClimatizationEnabled"] is False
    assert sent["isEnabled"] is True
    assert sent["chargingOption"] == "MANUAL"
    assert sent["preferredChargingTimes"] == {"start": "23:00", "end": "01:00"}
    assert sent["circle"] == DEPARTURE_MANUAL["circle"]
    assert "triggerDateTime" not in sent
    assert hass.states.get(SENSOR_1).attributes["climatisation"] is False


@pytest.mark.parametrize(
    ("charging", "api_option"), [("off", "OFF"), ("optimized", "AUTO")]
)
async def test_charging_without_window(
    hass: HomeAssistant, mock_send_command: AsyncMock, charging: str, api_option: str
) -> None:
    """Off and optimized charging send no charging window."""
    await setup_mock_porscheconnect_config_entry(hass)

    await _set_departure(hass, departure_id=1, charging=charging)
    [sent] = _sent_list(mock_send_command)
    assert sent["chargingOption"] == api_option
    assert "preferredChargingTimes" not in sent
    assert hass.states.get(SENSOR_1).attributes["charging"] == charging


async def test_preferred_times_needs_window(
    hass: HomeAssistant, departures_vehicle, mock_send_command: AsyncMock
) -> None:
    """Preferred charging times need a start and end; others take none."""
    departure = departures_vehicle.data["DEPARTURES"]["list"][0]
    departure["chargingOption"] = "AUTO"
    del departure["preferredChargingTimes"]
    await setup_mock_porscheconnect_config_entry(hass)

    with pytest.raises(ServiceValidationError):
        await _set_departure(hass, departure_id=1, charging="preferred_times")
    with pytest.raises(ServiceValidationError):
        await _set_departure(hass, departure_id=1, charging_start="22:00")
    mock_send_command.assert_not_awaited()

    await _set_departure(
        hass,
        departure_id=1,
        charging="preferred_times",
        charging_start="00:15",
        charging_end="05:45",
    )
    [sent] = _sent_list(mock_send_command)
    assert sent["chargingOption"] == "MANUAL"
    assert sent["preferredChargingTimes"] == {"start": "00:15", "end": "05:45"}


async def test_change_window_only(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Changing one end of the window keeps the other."""
    await setup_mock_porscheconnect_config_entry(hass)

    await _set_departure(hass, departure_id=1, charging_start="22:30")
    [sent] = _sent_list(mock_send_command)
    assert sent["preferredChargingTimes"] == {"start": "22:30", "end": "01:00"}


async def test_add_departure(hass: HomeAssistant, mock_send_command: AsyncMock) -> None:
    """Without an id a departure is added, and gets a sensor."""
    await hass.config.async_set_time_zone("America/New_York")
    await setup_mock_porscheconnect_config_entry(hass)

    result = await _set_departure(
        hass,
        departure_time="2026-12-16 06:45:00",
        repeat_on=["saturday", "monday"],
        climatisation=True,
    )
    assert result == {"departure_id": 2}

    first, added = _sent_list(mock_send_command)
    assert first["id"] == 1
    assert added == {
        "id": 2,
        "isEnabled": True,
        "triggerDateTimeWithOffset": "2026-12-16T06:45:00-05:00",
        "repeatOn": ["MONDAY", "SATURDAY"],
        "chargingOption": "AUTO",
        "isClimatizationEnabled": True,
    }
    await hass.async_block_till_done()
    state = hass.states.get(SENSOR_2)
    assert state.state == "2026-12-16T11:45:00+00:00"


async def test_add_departure_needs_time(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """A new departure needs a departure time."""
    await setup_mock_porscheconnect_config_entry(hass)
    with pytest.raises(ServiceValidationError):
        await _set_departure(hass, climatisation=True)
    mock_send_command.assert_not_awaited()


async def test_unknown_departure(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Changing or removing a departure that does not exist fails."""
    await setup_mock_porscheconnect_config_entry(hass)
    with pytest.raises(ServiceValidationError):
        await _set_departure(hass, departure_id=7, enabled=False)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_REMOVE_DEPARTURE,
            {"vehicle": get_device_id(hass), "departure_id": 7},
            blocking=True,
        )
    mock_send_command.assert_not_awaited()


async def test_remove_departure(
    hass: HomeAssistant, mock_send_command: AsyncMock
) -> None:
    """Removing a departure sends the list without it and removes its sensor."""
    await setup_mock_porscheconnect_config_entry(hass)
    assert hass.states.get(SENSOR_1) is not None

    await hass.services.async_call(
        DOMAIN,
        SERVICE_REMOVE_DEPARTURE,
        {"vehicle": get_device_id(hass), "departure_id": 1},
        blocking=True,
    )
    assert _sent_list(mock_send_command) == []
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR_1) is None
    assert er.async_get(hass).async_get(SENSOR_1) is None


async def test_concurrent_edits_do_not_overwrite(
    hass: HomeAssistant, departures_vehicle
) -> None:
    """Edits sent at once each start from the list the previous one sent."""
    sent: list[list[dict]] = []

    async def _send(payload):
        # The stored overview is not updated, like a lagging API.
        sent.append(copy.deepcopy(payload["payload"]["list"]))
        await asyncio.sleep(0)
        return RemoteServiceStatus({"status": {"result": "PERFORMED"}})

    await setup_mock_porscheconnect_config_entry(hass)
    with patch(
        "pyporscheconnectapi.remote_services.RemoteServices._send_command",
        AsyncMock(side_effect=_send),
    ):
        await asyncio.gather(
            _set_departure(hass, departure_id=1, enabled=False),
            _set_departure(hass, departure_id=1, climatisation=False),
        )

    last = sent[-1][0]
    assert last["isEnabled"] is False
    assert last["isClimatizationEnabled"] is False


async def test_rejected_command_raises(hass: HomeAssistant, departures_vehicle) -> None:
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
        await _set_departure(hass, departure_id=1, enabled=False)
    assert hass.states.get(SENSOR_1).attributes["enabled"] is True


async def test_vehicle_without_departures(hass: HomeAssistant, mock_connection) -> None:
    """The services refuse vehicles without departure timers."""
    await setup_mock_porscheconnect_config_entry(hass)
    with pytest.raises(ServiceValidationError):
        await _set_departure(hass, departure_time="2026-12-16 06:45:00")
