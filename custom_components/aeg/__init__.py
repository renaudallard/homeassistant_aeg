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

"""AEG appliance integration.

An entry owns one AEG account and the appliances on it. The token pair lives in
the entry rather than in memory, because renewing rotates the refresh token and
a pair that is not written back leaves the account unreachable after a restart.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_COUNTRY, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from . import cards
from .api import AegApi
from .auth import AegAuth, Tokens
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_BASE_URL,
    CONF_BRAND,
    CONF_EXPIRES_AT,
    CONF_REFRESH_TOKEN,
    CONF_WS_URL,
    DOMAIN,
    OCP_BASE_URL,
    Brand,
    brand_for,
)
from .coordinator import AegCoordinator, capability_store
from .entity import provided
from .errors import AegError

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.UPDATE,
]


# The last client of each entry, which outlives its unloading.
_CLIENTS: HassKey[dict[str, AegApi]] = HassKey(f"{DOMAIN}_clients")


@dataclass
class AegData:
    """What an entry needs while it is loaded."""

    api: AegApi
    coordinator: AegCoordinator


type AegConfigEntry = ConfigEntry[AegData]


@callback
def _clients(hass: HomeAssistant) -> dict[str, AegApi]:
    """The last client of each entry, whose renewals a stop waits for."""
    if _CLIENTS in hass.data:
        return hass.data[_CLIENTS]
    clients = hass.data[_CLIENTS] = {}

    async def keep_renewals(_event: Event) -> None:
        """Home Assistant does not wait for a task it does not know of."""
        for api in clients.values():
            api.close()
        await asyncio.gather(*(api.settle() for api in clients.values()))

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, keep_renewals)
    return clients


async def async_setup_entry(hass: HomeAssistant, entry: AegConfigEntry) -> bool:
    """Set up an AEG account."""
    clients = _clients(hass)
    if previous := clients.get(entry.entry_id):
        # A renewal can outlast the unloading, and brings the token to go on
        # with. It is waited for here and not there, because an unload that is
        # cancelled leaves the entry stuck until Home Assistant restarts.
        await previous.settle()
    version = (await async_get_integration(hass, DOMAIN)).version or "0"
    await cards.register(hass, version)
    if hass.is_stopping:
        # The stop has been through the clients, and would not wait for a
        # renewal of this one. Nothing is awaited from here until it is known.
        raise ConfigEntryNotReady("Home Assistant is stopping")
    session = async_get_clientsession(hass)
    country = entry.data[CONF_COUNTRY]
    # Entries made before there were two of them hold no brand and are AEG.
    brand = brand_for(entry.data.get(CONF_BRAND))
    auth = AegAuth(session, country, entry.data[CONF_BASE_URL], brand)
    tokens = Tokens(
        access_token=entry.data[CONF_ACCESS_TOKEN],
        refresh_token=entry.data[CONF_REFRESH_TOKEN],
        expires_at=entry.data[CONF_EXPIRES_AT],
    )

    held = tokens.refresh_token

    async def store(renewed: Tokens) -> None:
        """Write a renewed pair back to the entry.

        Unless it holds a pair this renewal did not come from. Signing in
        again while one is under way puts another login's there, for what may
        be another region, and that is the one to keep.
        """
        nonlocal held
        if hass.config_entries.async_get_entry(entry.entry_id) is None:
            # Removed meanwhile, and there is nothing left to write it to.
            return
        if entry.data[CONF_REFRESH_TOKEN] != held:
            _LOGGER.debug("signed in again during a renewal, keeping the new sign in")
            return
        held = renewed.refresh_token
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_ACCESS_TOKEN: renewed.access_token,
                CONF_REFRESH_TOKEN: renewed.refresh_token,
                CONF_EXPIRES_AT: renewed.expires_at,
            },
        )

    api = AegApi(
        session,
        auth,
        tokens,
        entry.data[CONF_BASE_URL],
        country,
        on_tokens=store,
        brand=brand,
    )
    clients[entry.entry_id] = api
    entry.async_on_unload(api.close)

    # The first refresh reads what every appliance can do and what it is
    # doing, and proves the stored tokens still work while it is at it.
    coordinator = AegCoordinator(hass, entry, api, session)
    await coordinator.async_config_entry_first_refresh()

    coordinator.start_stream(await _stream_url(hass, entry, auth, (country, brand)))
    # Should the rest of this setup raise, Home Assistant runs these before it
    # gives up on the entry, so a connection to the cloud cannot outlive the
    # entry that opened it.
    entry.async_on_unload(coordinator.stop_stream)
    entry.async_on_unload(coordinator.stop_waiting)

    entry.runtime_data = AegData(api=api, coordinator=coordinator)
    _forget_what_is_gone(hass, entry, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _forget_what_is_gone(
    hass: HomeAssistant, entry: AegConfigEntry, coordinator: AegCoordinator
) -> None:
    """Drop entities this account no longer has.

    An earlier version made one for every field an appliance described,
    including the ones it does not have, and those stay in the register until
    something removes them.

    Knowing of nothing is not the same as knowing there is nothing. Only the
    appliances this account has just listed are compared against what they
    describe: a listing that arrived without one of them, for a moment or for
    good, is not the account saying that appliance has gone, and taking its
    entities away would take the history and the automations on them too.

    What kind of entity a field becomes is compared as well as whether it has
    one. A field can move from one platform to another between versions, and
    the entity left on the old one is as dead as one whose field has gone: it
    keeps the name and sits there with nothing to say.
    """
    keep = provided(coordinator)
    # One the cloud would not describe is listed with nothing it can do,
    # which says nothing about what it has.
    listed = tuple(
        appliance_id
        for appliance_id, appliance in coordinator.data.items()
        if appliance.capabilities
    )
    registry = er.async_get(hass)
    for existing in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = existing.unique_id
        if not any(unique_id.startswith(f"{one}-") for one in listed):
            _LOGGER.debug(
                "leaving %s alone, this listing said nothing of its appliance",
                existing.entity_id,
            )
            continue
        becomes = keep.get(unique_id) or next(
            (
                platform
                for field, platform in keep.items()
                if unique_id.startswith(f"{field}-")
            ),
            None,
        )
        if becomes == existing.domain:
            continue
        _LOGGER.debug(
            "dropping %s, the appliance %s",
            existing.entity_id,
            "does not report it" if becomes is None else f"reports it as a {becomes}",
        )
        registry.async_remove(existing.entity_id)


def _same_region(one: str, other: str) -> bool:
    """Whether two addresses are in the same region, as far as they name one.

    api.eu.ocp.electrolux.one and ws.eu.ocp.electrolux.one are. The global
    address, which an account can be on instead, names none.
    """
    hosts = (urlsplit(url).hostname or "" for url in (one, other, OCP_BASE_URL))
    return len({host.partition(".")[2] for host in hosts}) < 3


async def _stream_url(
    hass: HomeAssistant,
    entry: AegConfigEntry,
    auth: AegAuth,
    asked_for: tuple[str, Brand],
) -> str:
    """Where the cloud pushes changes for this account.

    Entries made before there was a stream do not have it, so it is looked up
    and kept. One the lookup names none for is asked again on the next start.
    Without it the integration polls, which is worse but works.

    One of another region than the appliances is looked up again. Changing the
    country could leave the old country's behind until 2026.12.4, for good.

    Signing in again since this setup began can move the entry to another
    country or brand than the one asked for here. That loads the entry again,
    which finds its own, so this one is dropped.
    """
    stored = entry.data.get(CONF_WS_URL)
    if stored and _same_region(stored, entry.data[CONF_BASE_URL]):
        return str(stored)
    try:
        url = (await auth.identity_provider()).ws_base_url
    except AegError as err:
        _LOGGER.debug("no endpoint to stream from, polling instead: %s", err)
        return ""
    if (entry.data[CONF_COUNTRY], brand_for(entry.data.get(CONF_BRAND))) != asked_for:
        return ""
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_WS_URL: url})
    return url


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: AegConfigEntry,
    device: dr.DeviceEntry,
) -> bool:
    """Whether a device can be deleted from the device page by hand.

    Only one the account has stopped listing. An appliance that is still on it
    would come back on the next look with a new device and no history, so
    letting it be deleted would look like it had worked and would not have.

    Taking an appliance off the account is done in the vendor app, and this is
    for tidying up after that has been done.
    """
    if entry.state is not ConfigEntryState.LOADED:
        # Nothing has been listed to tell an appliance still on the account
        # from one that has gone, so it is kept until something has.
        return False
    listed = set(entry.runtime_data.coordinator.data)
    return not any(
        domain == DOMAIN and appliance_id in listed
        for domain, appliance_id in device.identifiers
    )


async def async_remove_entry(hass: HomeAssistant, entry: AegConfigEntry) -> None:
    """Leave nothing behind when an account is removed."""
    _clients(hass).pop(entry.entry_id, None)
    await capability_store(hass, entry).async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: AegConfigEntry) -> bool:
    """Unload an AEG account.

    The stream goes first, and again afterwards through the callback above,
    which does nothing the second time. Stopping it here rather than leaving
    it to that keeps a pushed change from arriving while the entities it would
    be about are being taken away. Nothing more is arranged from here on
    either, since a look that a command brought on is let finish.
    """
    coordinator = entry.runtime_data.coordinator
    coordinator.stop_waiting()
    await coordinator.stop_stream()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
