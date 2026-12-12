"""Config flow for Homecast."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from pyhomecast import HomecastAuthError, HomecastClient, HomecastConnectionError
import voluptuous as vol

from homeassistant.components.application_credentials import (
    AuthorizationServer,
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlowResult
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .application_credentials import authorization_server_context
from .const import (
    API_BASE_URL,
    CONF_API_URL,
    CONF_MODE,
    CONF_OAUTH_AUTHORIZE_URL,
    CONF_OAUTH_TOKEN_URL,
    CONF_WS_PORT,
    DOMAIN,
    MODE_CLOUD,
    MODE_COMMUNITY,
    SCOPES,
)

_LOGGER = logging.getLogger(__name__)

_REDIRECT_URI = "https://my.home-assistant.io/redirect/oauth"


def _ws_port(value: object) -> int | None:
    """Treat malformed or legacy TXT records as an unreported port."""
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not isinstance(value, str) or not 1 <= len(value) <= 5:
        return None
    if not value.isascii() or not value.isdecimal():
        return None
    port = int(value)
    return port if 1 <= port <= 65535 else None


def _discovered_origin(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


class HomecastFlowHandler(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Handle a config flow for Homecast."""

    DOMAIN = DOMAIN

    def __init__(self) -> None:
        """Initialize the flow handler."""
        super().__init__()
        self._community_data: dict[str, Any] | None = None
        self._discovered_ws_port: int | None = None
        self._discovered_url: str | None = None

    @property
    def logger(self) -> logging.Logger:
        """Return logger."""
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        """Extra data to include in the authorize URL.

        Homecast OAuth requires explicit scope to grant device control access.
        """
        return {"scope": SCOPES}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow start — choose cloud or community."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["cloud", "community"],
        )

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Cloud mode — dynamically register OAuth credentials."""
        client = HomecastClient(
            session=async_get_clientsession(self.hass), api_url=API_BASE_URL
        )
        try:
            result = await client.register_client(
                redirect_uri="https://my.home-assistant.io/redirect/oauth"
            )
        except (HomecastConnectionError, HomecastAuthError) as err:
            _LOGGER.error("Failed to register OAuth client: %s", err)
            return self.async_abort(reason="cannot_connect")

        await async_import_client_credential(
            self.hass,
            DOMAIN,
            ClientCredential(
                result["client_id"],
                result.get("client_secret", ""),
            ),
        )
        return await super().async_step_user(user_input)

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """A Homecast Community relay announced itself on the network.

        The relay publishes `_homecast._tcp` with a TXT record carrying a
        stable id — stable across renames and new DHCP leases, which is what
        stops a relay that moved address being offered as a second
        integration. Older relays publish no TXT at all, so fall back to the
        Bonjour instance name.
        """
        properties = discovery_info.properties or {}
        instance_id = properties.get("id") or discovery_info.name.split(".")[0]

        await self.async_set_unique_id(f"community:{instance_id}")
        host = discovery_info.host
        port = discovery_info.port or 5656
        api_url = _discovered_origin(host, port)
        self._discovered_ws_port = _ws_port(properties.get("ws"))
        self._abort_if_unique_id_configured(
            updates={CONF_API_URL: api_url, CONF_WS_PORT: self._discovered_ws_port}
        )

        self._discovered_url = api_url
        self.context["title_placeholders"] = {
            "name": discovery_info.name.split(".")[0],
        }
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the discovered relay, then run the normal community flow."""
        if user_input is not None:
            return await self.async_step_community({CONF_API_URL: self._discovered_url})

        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={"url": self._discovered_url or ""},
        )

    async def async_step_community(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Community mode — enter server URL, then OAuth."""
        errors: dict[str, str] = {}

        if user_input is not None:
            api_url = user_input[CONF_API_URL].rstrip("/")

            # Dynamically register an OAuth client with the community server
            client = HomecastClient(
                session=async_get_clientsession(self.hass), api_url=api_url
            )
            try:
                result = await client.register_client(redirect_uri=_REDIRECT_URI)
            except (HomecastConnectionError, HomecastAuthError) as err:
                _LOGGER.error("Failed to register with community server: %s", err)
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error registering with community server")
                errors["base"] = "unknown"
            else:
                # Import the dynamically obtained credentials
                await async_import_client_credential(
                    self.hass,
                    DOMAIN,
                    ClientCredential(
                        result["client_id"],
                        result.get("client_secret", ""),
                    ),
                )

                # Store community data for later steps
                self._community_data = {
                    CONF_MODE: MODE_COMMUNITY,
                    CONF_API_URL: api_url,
                    CONF_OAUTH_AUTHORIZE_URL: f"{api_url}/oauth/authorize",
                    CONF_OAUTH_TOKEN_URL: f"{api_url}/oauth/token",
                }

                if api_url == self._discovered_url and self._discovered_ws_port:
                    self._community_data[CONF_WS_PORT] = self._discovered_ws_port

                # Kick off the OAuth flow against the community server
                return await self.async_step_pick_implementation()

        return self.async_show_form(
            step_id="community",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_URL, default="http://localhost:5656"): str,
                }
            ),
            errors=errors,
        )

    async def async_step_pick_implementation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Override to set authorization server context for community mode."""
        if self._community_data:
            with authorization_server_context(
                AuthorizationServer(
                    authorize_url=self._community_data[CONF_OAUTH_AUTHORIZE_URL],
                    token_url=self._community_data[CONF_OAUTH_TOKEN_URL],
                )
            ):
                return await super().async_step_pick_implementation(user_input)
        return await super().async_step_pick_implementation(user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle re-authentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm re-authentication."""
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Create an entry after OAuth flow completes."""
        # Determine mode and API URL
        if self._community_data:
            api_url = self._community_data[CONF_API_URL]
            mode = MODE_COMMUNITY
        else:
            api_url = API_BASE_URL
            mode = MODE_CLOUD

        token = data[CONF_TOKEN][CONF_ACCESS_TOKEN]
        client = HomecastClient(
            session=async_get_clientsession(self.hass), api_url=api_url
        )
        client.authenticate(token)

        try:
            state = await client.get_state()
        except HomecastAuthError:
            return self.async_abort(reason="invalid_auth")
        except HomecastConnectionError:
            return self.async_abort(reason="cannot_connect")
        except Exception:
            _LOGGER.exception("Unexpected error during Homecast setup")
            return self.async_abort(reason="unknown")

        _LOGGER.info("Homecast connected: found %d home(s)", len(state.homes))

        # Use the first home's ID as a stable per-account unique identifier
        home_ids = sorted(home.home_id or home.key for home in state.homes.values())
        unique_id = home_ids[0] if home_ids else api_url
        await self.async_set_unique_id(unique_id)

        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=data
            )

        self._abort_if_unique_id_configured()

        # Merge community data (api_url, oauth URLs) into the entry
        data[CONF_MODE] = mode
        if self._community_data:
            data.update(self._community_data)

        title = "Homecast Community" if mode == MODE_COMMUNITY else "Homecast"
        return self.async_create_entry(title=title, data=data)
