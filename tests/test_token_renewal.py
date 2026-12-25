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

"""Tests for renewing the access token.

The service refuses to mint a token when it issued one moments ago, answering
429 with cas_3404. The app recovers by keeping the token it holds, and so does
this, because the margin that triggers a renewal is shorter than the life left
in the token.

A refresh token it will not take at all is a different answer, and has to reach
Home Assistant as a reason to sign in again rather than as a call to retry.
"""

import asyncio
import gc
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_COUNTRY,
    CONF_EMAIL,
    CONF_PASSWORD,
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.aeg import _CLIENTS
from custom_components.aeg.api import AegApi
from custom_components.aeg.auth import AegAuth, IdentityProvider, Tokens
from custom_components.aeg.const import (
    CONF_ACCESS_TOKEN,
    CONF_BASE_URL,
    CONF_BRAND,
    CONF_EXPIRES_AT,
    CONF_REFRESH_TOKEN,
    CONF_WS_URL,
    DOMAIN,
)
from custom_components.aeg.errors import (
    AegAuthError,
    AegConnectionError,
    AegTooManyRequests,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _api(auth: AsyncMock, tokens: Tokens) -> AegApi:
    return AegApi(MagicMock(), auth, tokens, "https://api.eu.ocp.electrolux.one", "BE")


async def test_a_refused_renewal_keeps_a_token_that_still_works() -> None:
    auth = AsyncMock()
    auth.refresh.side_effect = AegTooManyRequests("too frequent")
    # Inside the renewal margin, so a renewal is attempted, but not yet expired.
    tokens = Tokens("an-access-token", "a-refresh-token", time.time() + 30)
    api = _api(auth, tokens)

    assert await api._access_token() == "an-access-token"
    auth.refresh.assert_awaited_once()


async def test_a_refused_renewal_is_fatal_once_the_token_is_dead() -> None:
    auth = AsyncMock()
    auth.refresh.side_effect = AegTooManyRequests("too frequent")
    tokens = Tokens("an-access-token", "a-refresh-token", time.time() - 10)
    api = _api(auth, tokens)

    with pytest.raises(AegTooManyRequests):
        await api._access_token()


async def test_a_renewed_pair_is_handed_to_the_listener() -> None:
    """Whatever stores the pair has to see the rotation, or the next start fails."""
    renewed = Tokens("a-new-token", "a-new-refresh-token", time.time() + 43200)
    auth = AsyncMock()
    auth.refresh.return_value = renewed
    seen: list[Tokens] = []

    async def remember(tokens: Tokens) -> None:
        seen.append(tokens)

    api = AegApi(
        MagicMock(),
        auth,
        Tokens("old", "old-refresh", time.time() - 1),
        "https://api.eu.ocp.electrolux.one",
        "BE",
        on_tokens=remember,
    )

    assert await api._access_token() == "a-new-token"
    assert seen == [renewed]
    assert api.tokens is renewed


async def test_a_live_token_is_used_without_asking_for_another() -> None:
    auth = AsyncMock()
    api = _api(auth, Tokens("an-access-token", "a-refresh-token", time.time() + 43200))

    assert await api._access_token() == "an-access-token"
    auth.refresh.assert_not_awaited()


def _answering(monkeypatch: pytest.MonkeyPatch, status: int, payload: Any) -> AegAuth:
    """A OneAccount client whose next call gets this answer."""

    async def answer(*_args: Any, **_kwargs: Any) -> tuple[int, Any]:
        return status, payload

    monkeypatch.setattr("custom_components.aeg.auth.http.request", answer)
    return AegAuth(MagicMock(), "BE")


async def test_a_spent_refresh_token_asks_for_a_new_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OneAccount turns this one down with a 400, not with the usual 401.

    Reported as anything but an authentication failure it would be retried for
    as long as the entry is loaded, and the account would never be asked for.
    """
    auth = _answering(
        monkeypatch,
        400,
        {"message": "Bad Request", "code": 400, "oneAccountError": "invalid_grant"},
    )

    with pytest.raises(AegAuthError):
        await auth.refresh(Tokens("an-access-token", "a-spent-refresh-token", 0.0))


async def test_a_refusal_that_is_not_about_the_account_is_still_worth_retrying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth = _answering(monkeypatch, 400, {"message": "Bad Request", "code": 400})

    with pytest.raises(AegConnectionError) as refused:
        await auth.refresh(Tokens("an-access-token", "a-refresh-token", 0.0))
    assert not isinstance(refused.value, AegAuthError)


async def test_an_answer_that_worked_is_not_read_as_a_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reason a call was refused only means anything on a refusal."""
    auth = _answering(
        monkeypatch,
        200,
        {
            "accessToken": "a-new-token",
            "refreshToken": "a-new-refresh-token",
            "expiresIn": 43200,
            "oneAccountError": "invalid_grant",
        },
    )

    renewed = await auth.refresh(Tokens("an-access-token", "a-refresh-token", 0.0))
    assert renewed.access_token == "a-new-token"


async def test_a_renewal_cut_short_still_keeps_the_new_pair() -> None:
    """The old refresh token is spent once the service answers.

    Stopping the stream or unloading the entry cancels whoever asked. Losing
    the answer at that point leaves only a spent token, and the next start
    has to sign in again.
    """
    renewed = Tokens("a-new-token", "a-new-refresh-token", time.time() + 43200)
    answered = asyncio.Event()
    stored: list[Tokens] = []

    async def refresh(tokens: Tokens) -> Tokens:
        await answered.wait()
        return renewed

    async def keep(tokens: Tokens) -> None:
        stored.append(tokens)

    auth = AsyncMock()
    auth.refresh.side_effect = refresh
    expired = Tokens("an-access-token", "a-refresh-token", time.time() - 10)
    api = AegApi(
        MagicMock(),
        auth,
        expired,
        "https://api.eu.ocp.electrolux.one",
        "BE",
        on_tokens=keep,
    )

    asking = asyncio.create_task(api.authorization())
    await asyncio.sleep(0)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking

    # Asked again while the first is still under way: the same renewal.
    again = asyncio.create_task(api.authorization())
    await asyncio.sleep(0)
    answered.set()
    assert await again == "Bearer a-new-token"
    assert stored == [renewed]
    auth.refresh.assert_awaited_once()


async def test_settling_waits_for_a_renewal_to_be_kept() -> None:
    """Loading the entry again reads the tokens it holds.

    Unloading cancelled whoever asked and went straight on, so the next start
    read the refresh token the renewal still running had just spent.
    """
    renewed = Tokens("a-new-token", "a-new-refresh-token", time.time() + 43200)
    answered = asyncio.Event()
    stored: list[Tokens] = []

    async def refresh(tokens: Tokens) -> Tokens:
        await answered.wait()
        return renewed

    async def keep(tokens: Tokens) -> None:
        stored.append(tokens)

    auth = AsyncMock()
    auth.refresh.side_effect = refresh
    expired = Tokens("an-access-token", "a-refresh-token", time.time() - 10)
    api = AegApi(
        MagicMock(),
        auth,
        expired,
        "https://api.eu.ocp.electrolux.one",
        "BE",
        on_tokens=keep,
    )

    asking = asyncio.create_task(api.authorization())
    await asyncio.sleep(0)
    asking.cancel()
    settling = asyncio.create_task(api.settle())
    await asyncio.sleep(0)
    assert not settling.done()

    answered.set()
    await settling
    assert stored == [renewed]

    # Nothing under way is nothing to wait for.
    await api.settle()


async def test_a_closed_client_makes_do_with_what_is_left_of_its_token() -> None:
    """A command sent as Home Assistant stops, by an automation for one.

    A token is renewed a minute before it runs out, and works until then.
    """
    auth = AsyncMock()
    nearly = Tokens("an-access-token", "a-refresh-token", time.time() + 30)
    api = _api(auth, nearly)
    api.close()
    assert await api.authorization() == "Bearer an-access-token"

    dead = Tokens("an-access-token", "a-refresh-token", time.time() - 10)
    api = _api(auth, dead)
    api.close()
    with pytest.raises(AegConnectionError):
        await api.authorization()
    auth.refresh.assert_not_called()


async def test_a_renewal_failing_after_its_caller_has_gone_is_not_an_error() -> None:
    """The entry going away cancels whoever asked, and the network can be down.

    Python before 3.14.9 reports a shielded task that fails after that with a
    traceback, for a renewal the next start simply tries again.
    """
    answered = asyncio.Event()

    async def refresh(tokens: Tokens) -> Tokens:
        await answered.wait()
        raise AegConnectionError("no network")

    auth = AsyncMock()
    auth.refresh.side_effect = refresh
    api = _api(auth, Tokens("an-access-token", "a-refresh-token", time.time() - 10))
    reported: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda loop, context: reported.append(context)
    )

    asking = asyncio.create_task(api.authorization())
    await asyncio.sleep(0)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking

    # Loading the entry again waits for it too, may be stopped doing so, and
    # never hears of the failure, which is for whoever asked.
    stopped = asyncio.create_task(api.settle())
    settling = asyncio.create_task(api.settle())
    await asyncio.sleep(0)
    stopped.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopped
    answered.set()
    await settling
    await asyncio.sleep(0)
    assert reported == []

    # Whoever is still there does hear of it.
    with pytest.raises(AegConnectionError):
        await api.authorization()

    # Nor is the one nobody heard of reported once it is thrown away.
    gc.collect()
    assert reported == []


@pytest.fixture
def answered() -> asyncio.Event:
    """Set when the cloud answers the renewal under way."""
    return asyncio.Event()


def _entry(hass: HomeAssistant, **more: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="someone@example.com",
        data={
            CONF_EMAIL: "someone@example.com",
            CONF_COUNTRY: "BE",
            CONF_BASE_URL: "https://api.eu.ocp.electrolux.one",
            CONF_ACCESS_TOKEN: "an-access-token",
            CONF_REFRESH_TOKEN: "a-refresh-token",
            CONF_EXPIRES_AT: time.time() + 43200,
            **more,
        },
    )
    entry.add_to_hass(hass)
    return entry


@contextmanager
def _washing_machine() -> Iterator[None]:
    """An account with a washing machine on it, and no stream opened."""

    def answer(name: str) -> AsyncMock:
        return AsyncMock(
            return_value=json.loads((FIXTURES / f"{name}.json").read_text())
        )

    with (
        patch.object(AegApi, "appliances", answer("wm-appliances")),
        patch.object(AegApi, "capabilities", answer("wm-capabilities")),
        patch.object(AegApi, "appliance_info", answer("wm-info")),
        patch("custom_components.aeg.coordinator.AegStream", autospec=True),
    ):
        yield


@pytest.fixture
async def renewing(
    hass: HomeAssistant, answered: asyncio.Event
) -> AsyncIterator[MockConfigEntry]:
    """A loaded entry in the middle of a renewal."""
    entry = _entry(hass, **{CONF_WS_URL: "wss://ws.eu.ocp.electrolux.one"})
    asked = asyncio.Event()

    async def refresh(self: AegAuth, tokens: Tokens) -> Tokens:
        asked.set()
        await answered.wait()
        return Tokens("a-new-token", "a-new-refresh-token", time.time() + 43200)

    with patch.object(AegAuth, "refresh", refresh), _washing_machine():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        asking = asyncio.create_task(
            entry.runtime_data.api._renew(rejected="an-access-token")
        )
        await asked.wait()
        assert entry.data[CONF_REFRESH_TOKEN] == "a-refresh-token"
        yield entry
        answered.set()
        await asking


async def test_a_renewal_under_way_at_a_stop_is_kept(
    hass: HomeAssistant, renewing: MockConfigEntry, answered: asyncio.Event
) -> None:
    """Home Assistant writes the entries a last time and is gone.

    It does not wait for what was already running when it was told to stop, so
    the last write held the refresh token the renewal had just spent.
    """
    written: list[str] = []

    @callback
    def final_write(_event: Event) -> None:
        written.append(renewing.data[CONF_REFRESH_TOKEN])

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, final_write)
    hass.loop.call_later(0.05, answered.set)
    await hass.async_stop()
    assert written == ["a-new-refresh-token"]


async def test_a_renewal_outlasting_the_unload_is_kept_at_a_stop(
    hass: HomeAssistant, renewing: MockConfigEntry, answered: asyncio.Event
) -> None:
    """The entry has gone by then, and the renewal it started has not."""
    written: list[str] = []

    @callback
    def final_write(_event: Event) -> None:
        written.append(renewing.data[CONF_REFRESH_TOKEN])

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, final_write)
    async with asyncio.timeout(5):
        # Unloading does not wait for it.
        assert await hass.config_entries.async_unload(renewing.entry_id)
    assert renewing.data[CONF_REFRESH_TOKEN] == "a-refresh-token"
    hass.loop.call_later(0.05, answered.set)
    await hass.async_stop()
    assert written == ["a-new-refresh-token"]


async def test_a_reload_cancelled_during_a_renewal_can_be_done_again(
    hass: HomeAssistant, renewing: MockConfigEntry, answered: asyncio.Event
) -> None:
    """A script stopped while it reloads the entry cancels the reload.

    Home Assistant leaves an entry whose unload is cancelled as it is, and
    refuses to load it again until it is restarted itself.
    """
    reloading = asyncio.create_task(hass.config_entries.async_reload(renewing.entry_id))
    async with asyncio.timeout(5):
        while renewing.state is not ConfigEntryState.SETUP_IN_PROGRESS:
            await asyncio.sleep(0)
    reloading.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reloading

    # The renewal is still under way, and this waits for what it brings.
    assert renewing.data[CONF_REFRESH_TOKEN] == "a-refresh-token"
    hass.loop.call_later(0.05, answered.set)
    assert await hass.config_entries.async_reload(renewing.entry_id)
    loaded = renewing.runtime_data.api
    assert loaded.tokens.refresh_token == "a-new-refresh-token"


@pytest.mark.parametrize("stopping", [False, True])
async def test_what_is_going_away_starts_no_renewal(
    hass: HomeAssistant,
    renewing: MockConfigEntry,
    answered: asyncio.Event,
    stopping: bool,
) -> None:
    """A command can outlive a reload or a stop and have its token refused then.

    Renewing for it spent the refresh token the entry had been loaded with
    again, or brought one that nobody was left to write.
    """
    old = renewing.runtime_data.api
    answered.set()
    if stopping:
        await hass.async_stop()
    else:
        assert await hass.config_entries.async_reload(renewing.entry_id)
    with (
        patch.object(AegAuth, "refresh") as refresh,
        pytest.raises(AegConnectionError),
    ):
        await old._renew(rejected=old.tokens.access_token)
    refresh.assert_not_called()


@pytest.mark.parametrize("working", [True, False])
@pytest.mark.parametrize("stopping", [True, False])
async def test_a_look_refused_while_going_away_changes_nothing(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    stopping: bool,
    working: bool,
) -> None:
    """A command is followed by a look, which is let finish.

    Its token being refused then was logged as a failed update, and made every
    entity unavailable when it was Home Assistant that was stopping. Nor is it
    the cloud having recovered, when the look before had failed.
    """
    entry = _entry(hass, **{CONF_WS_URL: "wss://ws.eu.ocp.electrolux.one"})
    asked = asyncio.Event()
    refused = asyncio.Event()
    listing = AegApi.appliances

    async def request(_session: Any, method: str, *_: Any, **__: Any) -> Any:
        if method == "PUT":
            return 200, {}
        asked.set()
        await refused.wait()
        return 401, {}

    with _washing_machine():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry.runtime_data.coordinator
        before = coordinator.data
        if not working:
            down = AsyncMock(side_effect=AegConnectionError("down"))
            with patch.object(AegApi, "appliances", down):
                await coordinator.async_refresh()
        assert coordinator.last_update_success is working
        caplog.clear()
        with (
            patch.object(AegApi, "appliances", listing),
            patch("custom_components.aeg.api.http.request", request),
        ):
            command = asyncio.create_task(
                coordinator.send(next(iter(before)), "waterSoftenerMode", "HARD")
            )
            async with asyncio.timeout(5):
                await asked.wait()
            if stopping:
                hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
                await asyncio.sleep(0)
            else:
                assert await hass.config_entries.async_unload(entry.entry_id)
            refused.set()
            await command
    assert coordinator.last_update_success is working
    assert coordinator.data is before
    assert not [one for one in caplog.records if one.levelno >= logging.ERROR]
    assert "recovered" not in caplog.text


async def test_nothing_is_set_up_once_home_assistant_is_stopping(
    hass: HomeAssistant, renewing: MockConfigEntry, answered: asyncio.Event
) -> None:
    """A reload under way at a stop goes on, and nothing waits for it.

    What it set up could start a renewal of its own after the clients there
    were had been waited for.
    """
    before = renewing.runtime_data.api
    answered.set()

    async def register(hass: HomeAssistant, version: str) -> None:
        hass.set_state(CoreState.stopping)

    # As late as it can land before there is a client to go through.
    with patch("custom_components.aeg.cards.register", register):
        assert not await hass.config_entries.async_reload(renewing.entry_id)
    hass.set_state(CoreState.running)
    assert renewing.state is ConfigEntryState.SETUP_RETRY
    assert hass.data[_CLIENTS] == {renewing.entry_id: before}


async def test_removing_an_account_forgets_its_client(
    hass: HomeAssistant, renewing: MockConfigEntry
) -> None:
    """The renewal ends with no entry to write to, which is not a failure."""
    async with asyncio.timeout(5):
        await hass.config_entries.async_remove(renewing.entry_id)
    assert not hass.data[_CLIENTS]


def _provider(region: str) -> IdentityProvider:
    return IdentityProvider(
        domain="gigya.com",
        api_key="an-api-key",
        brand="aeg",
        http_base_url=f"https://api.{region}.ocp.electrolux.one",
        ws_base_url=f"wss://ws.{region}.ocp.electrolux.one",
    )


async def _sign_in_again(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    provider: IdentityProvider,
    account: dict[str, str],
) -> None:
    """Go through the page for it, which schedules a reload of the entry."""
    auth = AsyncMock()
    auth.identity_provider.return_value = provider
    auth.exchange.return_value = Tokens(
        "a-signed-in-token", "a-signed-in-refresh-token", time.time() + 43200
    )
    with (
        patch("custom_components.aeg.config_flow.AegAuth", return_value=auth),
        patch(
            "custom_components.aeg.config_flow.GigyaClient", return_value=AsyncMock()
        ),
    ):
        flow = await entry.start_reconfigure_flow(hass)
        await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"next_step_id": "password"}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"],
            {
                CONF_EMAIL: "someone@example.com",
                CONF_COUNTRY: "BE",
                CONF_PASSWORD: "hunter2",
                **account,
            },
        )
    assert result["reason"] == "reconfigure_successful"


@pytest.mark.parametrize(("country", "region"), [("BE", "eu"), ("US", "us")])
async def test_signing_in_again_during_a_renewal_keeps_the_new_sign_in(
    hass: HomeAssistant,
    renewing: MockConfigEntry,
    answered: asyncio.Event,
    country: str,
    region: str,
) -> None:
    """The renewal ends after the sign in, and brings the old login's pair.

    Writing that over the new one lost the sign in, and with the country
    changed it left one region's tokens beside another's address.
    """
    await _sign_in_again(hass, renewing, _provider(region), {CONF_COUNTRY: country})
    # Loading the entry again waits for the renewal to end.
    answered.set()
    await hass.async_block_till_done()

    assert renewing.data[CONF_REFRESH_TOKEN] == "a-signed-in-refresh-token"
    assert renewing.data[CONF_BASE_URL] == f"https://api.{region}.ocp.electrolux.one"
    loaded = renewing.runtime_data.api
    assert loaded.tokens.refresh_token == "a-signed-in-refresh-token"

    # What is loaded now has its renewals kept, and not only the first.
    for turn in ("first", "second"):
        pair = Tokens(f"the-{turn}-token", f"the-{turn}-refresh-token", time.time())
        with patch.object(AegAuth, "refresh", return_value=pair):
            await loaded._renew(rejected=loaded.tokens.access_token)
        assert renewing.data[CONF_REFRESH_TOKEN] == pair.refresh_token


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("during", ["the first look", "the lookup"])
@pytest.mark.parametrize("account", [{CONF_COUNTRY: "US"}, {CONF_BRAND: "electrolux"}])
async def test_moving_account_during_a_setup_keeps_the_new_stream(
    hass: HomeAssistant, account: dict[str, str], during: str, named: bool
) -> None:
    """An entry without a stream address looks up where it is, once.

    The answer for the old country came in after the sign in and was kept, in
    place of the new address or of none, and is never asked for again.
    """
    entry = _entry(hass)
    asked = asyncio.Event()
    signed_in = asyncio.Event()

    async def held_up(at: str) -> None:
        if at == during:
            asked.set()
            await signed_in.wait()

    listing = json.loads((FIXTURES / "wm-appliances.json").read_text())

    async def look(self: AegApi) -> Any:
        await held_up("the first look")
        return listing

    async def look_up(self: AegAuth) -> IdentityProvider:
        if (self._country, self._brand.key) != ("BE", "aeg"):
            return _provider("us")
        await held_up("the lookup")
        return _provider("eu")

    with (
        _washing_machine(),
        patch.object(AegApi, "appliances", look),
        patch.object(AegAuth, "identity_provider", look_up),
    ):
        setup = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
        async with asyncio.timeout(5):
            await asked.wait()
        us = _provider("us")
        await _sign_in_again(
            hass, entry, us if named else replace(us, ws_base_url=""), account
        )
        signed_in.set()
        await setup
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_WS_URL] == us.ws_base_url


@pytest.mark.parametrize(
    ("base", "stream"),
    [
        ("https://api.ocp.electrolux.one", "wss://ws.eu.ocp.electrolux.one"),
        ("https://api.eu.ocp.electrolux.one", "wss://ws.ocp.electrolux.one"),
        ("https://api.ocp.electrolux.one", "wss://ws.ocp.electrolux.one"),
    ],
)
async def test_a_global_address_is_in_no_other_region(
    hass: HomeAssistant, base: str, stream: str
) -> None:
    """An account can be on it, and its stream is not to be asked for each start."""
    entry = _entry(hass, **{CONF_BASE_URL: base, CONF_WS_URL: stream})
    with (
        _washing_machine(),
        patch.object(AegAuth, "identity_provider") as look_up,
        patch("custom_components.aeg.AegCoordinator.start_stream") as start,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    look_up.assert_not_called()
    start.assert_called_once_with(stream)


@pytest.mark.parametrize(
    ("held", "looked_up", "opened"),
    [
        ("us", True, "us"),
        ("eu", True, "us"),
        # Left for the next start, and polling until then.
        ("eu", False, None),
    ],
)
async def test_a_stream_of_another_region_is_looked_up_again(
    hass: HomeAssistant, held: str, looked_up: bool, opened: str | None
) -> None:
    """Changing the country could leave the old one's address in the entry."""
    us = _provider("us")
    entry = _entry(
        hass,
        **{
            CONF_COUNTRY: "US",
            CONF_BASE_URL: us.http_base_url,
            CONF_WS_URL: _provider(held).ws_base_url,
        },
    )
    look_up = AsyncMock(
        return_value=us, side_effect=None if looked_up else AegConnectionError("down")
    )
    with (
        _washing_machine(),
        patch.object(AegAuth, "identity_provider", look_up),
        patch("custom_components.aeg.AegCoordinator.start_stream") as start,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    # The right one costs nothing.
    assert look_up.await_count == (held != "us")
    start.assert_called_once_with(_provider(opened).ws_base_url if opened else "")
    assert entry.data[CONF_WS_URL] == _provider(opened or held).ws_base_url
