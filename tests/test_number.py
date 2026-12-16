"""Test porscheconnect number."""
from unittest.mock import MagicMock

import pytest
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.number import SERVICE_SET_VALUE
from homeassistant.const import (
    ATTR_ENTITY_ID,
)
from homeassistant.core import HomeAssistant

from . import setup_mock_porscheconnect_config_entry

TEST_CHARGING_LEVEL_NUMBER_ENTITY_ID = "number.taycan_turbo_s_target_state_of_charge"


@pytest.mark.asyncio
async def test_number(hass: HomeAssistant, mock_set_charging_level: MagicMock) -> None:
    """Verify device information includes expected details."""

    await setup_mock_porscheconnect_config_entry(hass)

    entity_state = hass.states.get(TEST_CHARGING_LEVEL_NUMBER_ENTITY_ID)
    assert entity_state
    assert entity_state.state == "25"
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: TEST_CHARGING_LEVEL_NUMBER_ENTITY_ID,
            "value": "58",
        },
        blocking=False,
    )
    await hass.async_block_till_done()
    mock_set_charging_level.assert_awaited_once_with(target_soc=58)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remove", "add", "expected"),
    [
        # Cayenne E3 E-Hybrid: departures, no charging settings or profiles.
        (["CHARGING_PROFILES"], {"DEPARTURES": {"list": []}}, False),
        # Departure-based vehicles with charging settings.
        (["CHARGING_PROFILES"], {"DEPARTURES": {"list": []}, "CHARGING_SETTINGS": {"targetSoc": 80}}, True),
        # Profile-based vehicle without profiles reported.
        (["CHARGING_PROFILES"], {}, False),
    ],
)
async def test_target_soc_only_when_supported(
    hass: HomeAssistant, mock_connection: MagicMock, remove, add, expected
) -> None:
    """The target SoC number exists only when the vehicle can change it."""
    for key in remove:
        mock_connection.data.pop(key)
    mock_connection.data.update(add)

    await setup_mock_porscheconnect_config_entry(hass)

    assert (hass.states.get(TEST_CHARGING_LEVEL_NUMBER_ENTITY_ID) is not None) is expected
