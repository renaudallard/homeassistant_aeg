# BSD 2-Clause License
#
# Copyright (c) 2026, Renaud Allard <renaud@allard.it>
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice, this
#    list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

"""Tests for how often the account is asked, given a stream.

Polling is the safety net under the stream. It only eases off once the stream
has proved it carries something, because a connection the cloud accepts and
then says nothing on would otherwise leave an appliance looked at once every
ten minutes.
"""

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.aeg.auth import Tokens
from custom_components.aeg.capability import Capability
from custom_components.aeg.const import CONF_REFRESH_TOKEN, DOMAIN
from custom_components.aeg.coordinator import (
    SCAN_INTERVAL,
    SCAN_INTERVAL_STREAMING,
    AegCoordinator,
    Appliance,
)
from custom_components.aeg.errors import AegAuthError, AegConnectionError


def _coordinator(hass: HomeAssistant) -> AegCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    return AegCoordinator(hass, entry, AsyncMock(), MagicMock())


class _Socket:
    """A connection that stays open and says nothing."""

    def __aiter__(self) -> "_Socket":
        return self

    async def __anext__(self) -> Any:
        await asyncio.sleep(3600)
        raise StopAsyncIteration


class _Connection:
    async def __aenter__(self) -> _Socket:
        return _Socket()

    async def __aexit__(self, *args: Any) -> bool:
        return False


class _Cloud:
    """A cloud that accepts a connection and holds it open."""

    def __init__(self) -> None:
        self.opened = 0

    def ws_connect(self, url: str, **kwargs: Any) -> _Connection:
        self.opened += 1
        return _Connection()


async def test_the_entry_owns_the_stream(hass: HomeAssistant) -> None:
    """It has to go when the entry does, so the entry is what holds it.

    Reaching into the entry is the only way to see whose task it is, and whose
    it is decides whether anything cancels it when the entry unloads.
    """
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    api = AsyncMock()
    api.authorization = AsyncMock(return_value="Bearer a-token")
    api.seconds_until_renewal = MagicMock(return_value=43200.0)
    cloud = _Cloud()
    coordinator = AegCoordinator(hass, entry, api, cloud)  # type: ignore[arg-type]
    coordinator.data = {"an-appliance": MagicMock()}

    coordinator.start_stream("wss://ws.eu.ocp.electrolux.one")
    await asyncio.sleep(0.05)
    assert cloud.opened == 1
    assert len(entry._background_tasks) == 1

    await coordinator.stop_stream()
    assert not entry._background_tasks


async def test_opening_a_stream_is_not_reason_enough_to_ease_off(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass)
    assert coordinator.update_interval == SCAN_INTERVAL

    coordinator._streaming(True)
    assert coordinator.update_interval == SCAN_INTERVAL


async def test_being_told_something_is(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass)
    coordinator.data = {}
    coordinator._streaming(True)

    message: dict[str, Any] = {
        "Payload": {
            "Appliances": [
                {
                    "ApplianceId": "an-appliance",
                    "Metrics": [{"Name": "doorState", "Value": "OPEN"}],
                }
            ]
        }
    }
    # Nothing on the account matches, so nothing was learned.
    coordinator._pushed(message)
    assert coordinator.update_interval == SCAN_INTERVAL

    appliance = MagicMock()
    appliance.reported = {"doorState": "CLOSED"}
    appliance.capabilities = []
    coordinator.data = {"an-appliance": appliance}
    coordinator._pushed(message)
    assert coordinator.update_interval == SCAN_INTERVAL_STREAMING


def _connectivity(value: str) -> dict[str, Any]:
    return {
        "Payload": {
            "Appliances": [
                {
                    "ApplianceId": "an-appliance",
                    "Metrics": [{"Name": "connectivityState", "Value": value}],
                }
            ]
        }
    }


async def test_a_pushed_connection_is_taken_at_its_word(hass: HomeAssistant) -> None:
    """The listing that would say so is ten minutes off while streaming."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 1800)}

    coordinator._pushed(_connectivity("disconnected"))
    assert coordinator.data["an-appliance"].connected is False

    coordinator._pushed(_connectivity("CONNECTED"))
    assert coordinator.data["an-appliance"].connected is True


async def test_a_push_about_something_else_leaves_the_connection_alone(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass)
    appliance = _washing("RUNNING", 1800)
    appliance.connected = False
    coordinator.data = {"an-appliance": appliance}

    coordinator._pushed(_said(1700))
    assert appliance.connected is False


async def test_a_stream_that_drops_puts_it_back(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass)
    coordinator.update_interval = SCAN_INTERVAL_STREAMING

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._streaming(False)
        await hass.async_block_till_done()

    assert coordinator.update_interval == SCAN_INTERVAL
    # The look already scheduled is ten minutes out, so shortening the
    # interval on its own leaves the appliance unwatched until it happens.
    asked.assert_called_once()


async def test_a_stream_that_drops_while_polling_asks_for_nothing(
    hass: HomeAssistant,
) -> None:
    """Every reconnect says the stream dropped, and most of them change nothing."""
    coordinator = _coordinator(hass)

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._streaming(False)
        await hass.async_block_till_done()

    assert coordinator.update_interval == SCAN_INTERVAL
    asked.assert_not_called()


def _washing(state: str, time_to_end: int) -> Appliance:
    """A machine that says what it is doing and how long is left of it."""
    return Appliance(
        id="an-appliance",
        name="Lave-linge",
        model="WM",
        info={},
        capabilities=[
            Capability(path="applianceState", access="read", kind="string"),
            Capability(path="timeToEnd", access="read", kind="number"),
        ],
        reported={"applianceState": state, "timeToEnd": time_to_end},
        connected=True,
        overrides={},
    )


def _said(time_to_end: int) -> dict[str, Any]:
    return {
        "Payload": {
            "Appliances": [
                {
                    "ApplianceId": "an-appliance",
                    "Metrics": [{"Name": "timeToEnd", "Value": time_to_end}],
                }
            ]
        }
    }


async def _wait_out_the_end(hass: HomeAssistant) -> None:
    """Let the moment the cycle should have finished go by."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=90))
    await hass.async_block_till_done()


async def test_it_looks_again_when_a_cycle_should_have_ended(
    hass: HomeAssistant,
) -> None:
    """The cloud goes quiet about the wash while the stream stays busy."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 120)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed(_said(30))
        # Streaming, so the next look of its own accord is ten minutes out.
        assert coordinator.update_interval == SCAN_INTERVAL_STREAMING
        await _wait_out_the_end(hass)

    asked.assert_called_once()


async def test_a_machine_that_is_not_running_is_not_waited_on(
    hass: HomeAssistant,
) -> None:
    """A finished wash puts the next programme's length where the time left was."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("END_OF_CYCLE", 120)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed(_said(30))
        await _wait_out_the_end(hass)

    asked.assert_not_called()


async def test_a_machine_with_a_while_to_go_is_not_waited_on(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 3600)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed(_said(1800))
        await _wait_out_the_end(hass)

    asked.assert_not_called()


async def test_counting_down_to_zero_books_one_look_and_not_sixty(
    hass: HomeAssistant,
) -> None:
    """Every second of the last minute would otherwise arrange its own."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 120)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        for left in range(50, 0, -1):
            coordinator._pushed(_said(left))
        await _wait_out_the_end(hass)

    asked.assert_called_once()


async def test_nothing_is_waited_on_once_the_entry_has_gone(
    hass: HomeAssistant,
) -> None:
    """An arranged look outliving its entry would ask about an account that has."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 120)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed(_said(30))
        coordinator.stop_waiting()
        await _wait_out_the_end(hass)

    asked.assert_not_called()


def _nested(state: str, time_to_end: int) -> Appliance:
    """A machine that keeps what it is doing under a group of its own.

    An air conditioner writes airConditioner/applianceState, an air purifier
    airPurifier/applianceState and a robot vacuum robot/applianceState. Three
    of the ten trees this has do it, and two of those three also count down.
    """
    return Appliance(
        id="an-appliance",
        name="Climatiseur",
        model="AC",
        info={},
        capabilities=[
            Capability(
                path="airConditioner/applianceState", access="read", kind="string"
            ),
            Capability(path="provRemainingTime", access="read", kind="number"),
        ],
        reported={
            "airConditioner": {"applianceState": state},
            "provRemainingTime": time_to_end,
        },
        connected=True,
        overrides={},
    )


def test_it_finds_what_an_appliance_is_doing_wherever_it_keeps_it(
    hass: HomeAssistant,
) -> None:
    running = _nested("RUNNING", 30)
    assert running.state_path == "airConditioner/applianceState"
    assert running.doing == "RUNNING"
    assert running.running is True

    # And the word is read whatever case the model writes it in.
    assert _nested("running", 30).running is True
    assert _nested("IDLE", 30).running is False


async def test_a_machine_that_nests_its_state_is_still_waited_on(
    hass: HomeAssistant,
) -> None:
    """It was not, because the state was looked for at the top level only."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _nested("RUNNING", 120)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed(
            {
                "Payload": {
                    "Appliances": [
                        {
                            "ApplianceId": "an-appliance",
                            "Metrics": [{"Name": "provRemainingTime", "Value": 30}],
                        }
                    ]
                }
            }
        )
        await _wait_out_the_end(hass)

    asked.assert_called_once()


async def test_a_busy_stream_still_leaves_room_for_a_look(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Polling is what catches what the cloud never pushes."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 3600)}
    looks = AsyncMock(return_value=coordinator.data)
    unsubscribe = coordinator.async_add_listener(lambda: None)
    try:
        with patch.object(coordinator, "_async_update_data", looks):
            for minutes in range(0, 120, 5):
                freezer.tick(timedelta(minutes=5))
                async_fire_time_changed(hass)
                await hass.async_block_till_done()
                coordinator._pushed(_said(3600 - minutes * 60))
    finally:
        unsubscribe()
    # Two hours of a push every five minutes, and a look every ten.
    assert looks.await_count >= 11


async def test_a_look_that_fails_is_tried_again_soon(hass: HomeAssistant) -> None:
    """Every entity is unavailable until one works."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    api = AsyncMock()
    api.appliances.side_effect = AegConnectionError("no answer")
    coordinator = AegCoordinator(hass, entry, api, MagicMock())
    coordinator.update_interval = SCAN_INTERVAL_STREAMING

    await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert coordinator.update_interval == SCAN_INTERVAL


async def test_a_signed_out_account_closes_the_stream(hass: HomeAssistant) -> None:
    """Otherwise it offers the refused token every half minute until it expires."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_REFRESH_TOKEN: "a-token"})
    entry.add_to_hass(hass)
    api = AsyncMock()
    api.tokens = Tokens("an-access-token", "a-token", 0.0)
    api.authorization = AsyncMock(return_value="Bearer a-token")
    api.seconds_until_renewal = MagicMock(return_value=43200.0)
    api.appliances.side_effect = AegAuthError("signed out")
    coordinator = AegCoordinator(hass, entry, api, _Cloud())  # type: ignore[arg-type]
    coordinator.data = {"an-appliance": MagicMock()}
    coordinator.start_stream("wss://ws.eu.ocp.electrolux.one")
    await asyncio.sleep(0.05)
    assert entry._background_tasks

    coordinator.update_interval = SCAN_INTERVAL_STREAMING

    # The flow that would follow needs a real account to sign in to again.
    with patch.object(entry, "async_start_reauth_if_available") as reauth:
        await coordinator.async_refresh()
    reauth.assert_called_once()

    assert not entry._background_tasks
    # Nothing is pushed any more, so a look that works again has to be soon.
    assert coordinator.update_interval == SCAN_INTERVAL


def _refused_look(
    hass: HomeAssistant, replaced: bool
) -> tuple[MockConfigEntry, AegCoordinator]:
    """A look the cloud refuses, the entry's token replaced or not meanwhile."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_REFRESH_TOKEN: "a-token"})
    entry.add_to_hass(hass)
    api = AsyncMock()
    api.tokens = Tokens("an-access-token", "a-token", 0.0)

    async def refused() -> None:
        if replaced:
            hass.config_entries.async_update_entry(
                entry, data={CONF_REFRESH_TOKEN: "a-signed-in-token"}
            )
        raise AegAuthError("signed out")

    api.appliances.side_effect = refused
    return entry, AegCoordinator(hass, entry, api, MagicMock())


@pytest.mark.parametrize(
    ("replaced", "state", "asks"),
    [
        (False, ConfigEntryState.LOADED, True),
        (True, ConfigEntryState.UNLOAD_IN_PROGRESS, False),
        (True, ConfigEntryState.LOADED, True),
    ],
)
async def test_a_refused_look_asks_to_sign_in_unless_somebody_just_has(
    hass: HomeAssistant, replaced: bool, state: ConfigEntryState, asks: bool
) -> None:
    """Loading the entry again clears the prompts there are, and then waits.

    A look still going on the old login was refused after that, and asked for
    a sign in that had just been done. With the entry loaded nobody has: a
    command outliving a reload can replace the token too, and the entry would
    stay unavailable without a word.
    """
    entry, coordinator = _refused_look(hass, replaced)
    entry.mock_state(hass, state)
    with patch.object(entry, "async_start_reauth_if_available") as reauth:
        await coordinator.async_refresh()
    assert reauth.called is asks
    assert not coordinator.last_update_success


@pytest.mark.parametrize(
    ("replaced", "outcome"),
    [(False, ConfigEntryAuthFailed), (True, ConfigEntryNotReady)],
)
async def test_a_refused_setup_asks_to_sign_in_unless_somebody_just_has(
    hass: HomeAssistant, replaced: bool, outcome: type[Exception]
) -> None:
    """The same while the entry is being set up, where the account is listed."""
    entry, coordinator = _refused_look(hass, replaced)
    entry.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
    with pytest.raises(outcome):
        await coordinator.async_config_entry_first_refresh()


@pytest.mark.parametrize(
    ("state", "reloaded"),
    [
        (ConfigEntryState.LOADED, True),
        (ConfigEntryState.UNLOAD_IN_PROGRESS, False),
        (ConfigEntryState.NOT_LOADED, False),
    ],
)
async def test_a_new_field_reloads_only_an_entry_still_there(
    hass: HomeAssistant, state: ConfigEntryState, reloaded: bool
) -> None:
    """Unloading waits for the store, and the reload would follow it."""
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    entry.mock_state(hass, state)
    coordinator = AegCoordinator(hass, entry, AsyncMock(), MagicMock())

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await coordinator._reload_seeing()

    assert reload.called is reloaded


async def test_a_change_pushed_as_a_link_is_looked_for(hass: HomeAssistant) -> None:
    """The app fetches what the link points to, and a look finds the same."""
    coordinator = _coordinator(hass)
    coordinator.data = {"an-appliance": _washing("RUNNING", 1800)}

    with patch.object(coordinator, "async_request_refresh", AsyncMock()) as asked:
        coordinator._pushed({"Payload": {"Appliances": [], "url": "/an-event"}})
        await hass.async_block_till_done()
        asked.assert_called_once()

        coordinator._pushed({"Payload": {"Appliances": [], "url": " "}})
        await hass.async_block_till_done()
        asked.assert_called_once()
