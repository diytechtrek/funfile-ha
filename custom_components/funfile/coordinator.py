"""Keeps the FunFile seedbox list in step with the public IP."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    FunFileAuthError,
    FunFileClient,
    FunFileError,
    clean_list_entries,
    detect_public_ip,
    parse_public_ips,
)
from .const import (
    CONF_AUTO_UPDATE,
    CONF_CHECK_INTERVAL,
    CONF_INCLUDE_IPV6,
    CONF_IP_ENTITY,
    CONF_IP_SOURCE,
    CONF_KEEP_IPS,
    CONF_LIST_REFRESH,
    CONF_REMOVE_PREVIOUS,
    CONF_SECRET,
    CONF_UPDATE_MODE,
    DEFAULT_OPTIONS,
    DOMAIN,
    EVENT_IP_UPDATED,
    IPV4_SERVICES,
    IPV6_SERVICES,
    MAX_BACKOFF_MINUTES,
    MAX_IPS_FROM_ENTITY,
    MODE_REPLACE,
    RETRY_HOLD_MINUTES,
    SOURCE_ENTITY,
)

_LOGGER = logging.getLogger(__name__)
STORAGE_VERSION = 1

type FunFileConfigEntry = ConfigEntry[FunFileCoordinator]


def _parse_time(value: object) -> datetime | None:
    """Parse a stored timestamp; anything unreadable counts as none."""
    if not isinstance(value, str):
        return None
    try:
        parsed = dt_util.parse_datetime(value)
    except ValueError:
        return None
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed


@dataclass
class FunFileData:
    """What the entities show."""

    public_ips: list[str] = field(default_factory=list)
    seedbox_ips: list[str] = field(default_factory=list)
    managed_ips: list[str] = field(default_factory=list)
    keep_ips: list[str] = field(default_factory=list)
    last_change: datetime | None = None

    @property
    def in_sync(self) -> bool:
        """True when every current public IP is on the FunFile list."""
        return bool(self.public_ips) and all(ip in self.seedbox_ips for ip in self.public_ips)


class FunFileCoordinator(DataUpdateCoordinator[FunFileData]):
    """Checks the public IP and updates FunFile when it changes."""

    config_entry: FunFileConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FunFileConfigEntry) -> None:
        self.options = {**DEFAULT_OPTIONS, **entry.options}
        self._base_interval = timedelta(minutes=int(self.options[CONF_CHECK_INTERVAL]))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=self._base_interval,
        )
        self._failures = 0
        self.client = FunFileClient(
            async_get_clientsession(hass),
            entry.data[CONF_API_KEY],
            entry.data[CONF_SECRET],
        )
        self.keep_ips, _ = parse_public_ips(self.options[CONF_KEEP_IPS])
        hours = int(self.options[CONF_LIST_REFRESH])
        self._list_refresh = timedelta(hours=hours) if hours > 0 else None
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._managed_ips: list[str] = []
        self._last_change: datetime | None = None
        self._seedbox_ips: list[str] | None = None
        self._listed_at: datetime | None = None
        self._public_ips: list[str] = []
        self._lock = asyncio.Lock()

    # ---- setup ----
    async def _async_setup(self) -> None:
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            stored = {}
        # The stored file is checked like any other input: only public IPs are
        # trusted, so an edited or damaged file cannot steer what is sent to FunFile.
        managed = stored.get("managed_ips")
        self._managed_ips, rejected = parse_public_ips(
            managed if isinstance(managed, list) else []
        )
        if rejected:
            _LOGGER.warning("Ignoring invalid stored IPs: %s", clean_list_entries(rejected))
        self._last_change = _parse_time(stored.get("last_change"))
        # The last list read from FunFile, so a restart need not read it again.
        if isinstance(stored.get("seedbox_ips"), list):
            self._seedbox_ips = clean_list_entries(stored["seedbox_ips"])
            self._listed_at = _parse_time(stored.get("listed_at"))

        entity_id = self.options.get(CONF_IP_ENTITY)
        if self.options[CONF_IP_SOURCE] == SOURCE_ENTITY and entity_id:

            @callback
            def _ip_entity_changed(event: Event[EventStateChangedData]) -> None:
                self.hass.async_create_task(self.async_request_refresh())

            self.config_entry.async_on_unload(
                async_track_state_change_event(self.hass, [entity_id], _ip_entity_changed)
            )

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "managed_ips": self._managed_ips,
                "last_change": self._last_change.isoformat() if self._last_change else None,
                "seedbox_ips": self._seedbox_ips,
                "listed_at": self._listed_at.isoformat() if self._listed_at else None,
            }
        )

    # ---- detection ----
    async def _async_detect(self) -> list[str]:
        if self.options[CONF_IP_SOURCE] == SOURCE_ENTITY:
            entity_id = self.options.get(CONF_IP_ENTITY)
            state = self.hass.states.get(entity_id) if entity_id else None
            if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
                raise UpdateFailed(f"{entity_id or 'The IP entity'} has no usable state")
            ips, rejected = parse_public_ips(state.state)
            if rejected:
                _LOGGER.debug("Ignoring non-public values from %s: %s", entity_id, rejected)
            if not ips:
                raise UpdateFailed(f"{entity_id} holds no public IP address")
            if len(ips) > MAX_IPS_FROM_ENTITY:
                raise UpdateFailed(
                    f"{entity_id} holds {len(ips)} addresses; at most "
                    f"{MAX_IPS_FROM_ENTITY} are accepted"
                )
            return ips

        session = async_get_clientsession(self.hass)
        ips: list[str] = []
        if v4 := await detect_public_ip(session, IPV4_SERVICES, 4):
            ips.append(v4)
        if self.options[CONF_INCLUDE_IPV6]:
            if v6 := await detect_public_ip(session, IPV6_SERVICES, 6):
                ips.append(v6)
            else:
                # Keep the last known IPv6 address rather than dropping it from FunFile.
                ips.extend(ip for ip in self._managed_ips if ":" in ip)
        if not ips:
            raise UpdateFailed("Could not detect the public IP address")
        return ips

    # ---- FunFile ----
    async def _async_refresh_list(self) -> list[str]:
        self._seedbox_ips = await self.client.async_list()
        self._listed_at = dt_util.utcnow()
        await self._async_save()
        return self._seedbox_ips

    def _list_is_due(self) -> bool:
        """Read the list only if never read, or the chosen refresh time has passed."""
        if self._seedbox_ips is None:
            return True
        if self._list_refresh is None:
            return False
        return self._listed_at is None or dt_util.utcnow() - self._listed_at > self._list_refresh

    async def _async_push(self, ips: list[str]) -> None:
        old = list(self._managed_ips)
        if self.options[CONF_UPDATE_MODE] == MODE_REPLACE:
            target = list(dict.fromkeys(ips + self.keep_ips))
            _LOGGER.info("Replacing FunFile seedbox IPs with %s", ", ".join(target))
            await self.client.async_replace(target)
        else:
            listed = await self._async_refresh_list()
            to_add = [ip for ip in ips if ip not in listed]
            to_remove: list[str] = []
            if self.options[CONF_REMOVE_PREVIOUS]:
                to_remove = [
                    ip for ip in old if ip not in ips and ip not in self.keep_ips and ip in listed
                ]
            if to_add:
                _LOGGER.info("Adding %s to FunFile", ", ".join(to_add))
                await self.client.async_add(to_add)
            if to_remove:
                _LOGGER.info("Removing previous %s from FunFile", ", ".join(to_remove))
                await self.client.async_remove(to_remove)

        self._managed_ips = ips
        self._last_change = dt_util.utcnow()
        await self._async_save()
        await self._async_refresh_list()
        self.hass.bus.async_fire(
            EVENT_IP_UPDATED,
            {"old_ips": old, "new_ips": ips, "seedbox_ips": list(self._seedbox_ips or [])},
        )

    def _snapshot(self) -> FunFileData:
        return FunFileData(
            public_ips=list(self._public_ips),
            seedbox_ips=list(self._seedbox_ips or []),
            managed_ips=list(self._managed_ips),
            keep_ips=list(self.keep_ips),
            last_change=self._last_change,
        )

    async def _async_update_data(self) -> FunFileData:
        async with self._lock:
            try:
                ips = await self._async_detect()
                self._public_ips = ips
                if self._list_is_due():
                    await self._async_refresh_list()
                if self.options[CONF_AUTO_UPDATE]:
                    changed = set(ips) != set(self._managed_ips)
                    missing = [ip for ip in ips if ip not in (self._seedbox_ips or [])]
                    if not changed and missing and self._in_retry_hold():
                        # We pushed this IP recently and FunFile still does not list
                        # it (for example the list is full). Pushing again on every
                        # check would send FunFile a steady stream of requests.
                        _LOGGER.warning(
                            "FunFile does not list %s although it was sent at %s; "
                            "not retrying for %s minutes. Use \"Update IP now\" to "
                            "retry sooner",
                            ", ".join(missing),
                            self._last_change,
                            RETRY_HOLD_MINUTES,
                        )
                    elif changed or missing:
                        _LOGGER.info(
                            "Public IP %s needs updating on FunFile (managed: %s)",
                            ", ".join(ips),
                            ", ".join(self._managed_ips) or "none",
                        )
                        await self._async_push(ips)
            except FunFileAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except FunFileError as err:
                self._back_off()
                raise UpdateFailed(str(err)) from err
            self._reset_backoff()
            return self._snapshot()

    def _in_retry_hold(self) -> bool:
        """True if the integration itself pushed to FunFile within the retry hold."""
        if self._last_change is None:
            return False
        return dt_util.utcnow() - self._last_change < timedelta(minutes=RETRY_HOLD_MINUTES)

    def _back_off(self) -> None:
        """Double the wait after each consecutive FunFile error, up to the cap."""
        self._failures += 1
        cap = max(self._base_interval, timedelta(minutes=MAX_BACKOFF_MINUTES))
        # Bound the exponent so a long outage cannot overflow the multiplication.
        wait = min(self._base_interval * 2 ** min(self._failures, 16), cap)
        self.update_interval = wait
        _LOGGER.warning(
            "FunFile request failed %s time(s) in a row; next check in %s",
            self._failures,
            wait,
        )

    def _reset_backoff(self) -> None:
        if self._failures:
            _LOGGER.info("FunFile reachable again; back to checking every %s", self._base_interval)
        self._failures = 0
        self.update_interval = self._base_interval

    # ---- called by the button and actions ----
    async def async_push_now(self) -> None:
        """Detect the public IP and push it to FunFile, even if unchanged."""
        async with self._lock:
            try:
                ips = await self._async_detect()
                self._public_ips = ips
                await self._async_push(ips)
            except FunFileAuthError as err:
                self.config_entry.async_start_reauth(self.hass)
                raise FunFileError(str(err)) from err
            except UpdateFailed as err:
                raise FunFileError(str(err)) from err
        self.async_set_updated_data(self._snapshot())

    async def async_refresh_list_now(self) -> None:
        """Read the seedbox list from FunFile now. Never writes anything."""
        async with self._lock:
            try:
                await self._async_refresh_list()
            except FunFileAuthError:
                self.config_entry.async_start_reauth(self.hass)
                raise
        self.async_set_updated_data(self._snapshot())

    async def async_manual(self, action: str, ips: list[str]) -> None:
        """Add, remove or replace IPs by hand."""
        async with self._lock:
            try:
                await getattr(self.client, f"async_{action}")(ips)
                if action == "remove":
                    self._managed_ips = [ip for ip in self._managed_ips if ip not in ips]
                    await self._async_save()
                await self._async_refresh_list()
            except FunFileAuthError:
                self.config_entry.async_start_reauth(self.hass)
                raise
        self.async_set_updated_data(self._snapshot())
