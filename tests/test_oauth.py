"""The sign-in asks for a token the REST API accepts."""

from homeassistant.core import HomeAssistant

from custom_components.homecast.application_credentials import (
    HomecastOAuth2Implementation,
)
from custom_components.homecast.const import (
    DOMAIN,
    OAUTH_AUTHORIZE_URL,
    OAUTH_TOKEN_URL,
)


def _implementation(hass: HomeAssistant, authorize_url: str, token_url: str):
    return HomecastOAuth2Implementation(
        hass, DOMAIN, "client", authorize_url, token_url, ""
    )


async def test_cloud_asks_for_the_rest_api(hass: HomeAssistant) -> None:
    data = _implementation(
        hass, OAUTH_AUTHORIZE_URL, OAUTH_TOKEN_URL
    ).extra_authorize_data
    assert data["resource"] == "https://api.homecast.cloud/rest"
    assert data["scope"] == "read write"
    assert data["code_challenge_method"] == "S256"


async def test_a_community_relay_is_asked_for_nothing_more(
    hass: HomeAssistant,
) -> None:
    data = _implementation(
        hass,
        "http://192.168.1.5:5656/oauth/authorize",
        "http://192.168.1.5:5656/oauth/token",
    ).extra_authorize_data
    assert "resource" not in data
