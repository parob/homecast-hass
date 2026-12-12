"""Unambiguous broadcast routing and Community relay discovery."""

from unittest.mock import AsyncMock, patch

from pyhomecast import HomecastState
import pytest

from custom_components.homecast.config_flow import _discovered_origin, _ws_port


@pytest.mark.parametrize("reverse", [True, False])
async def test_duplicate_suffix(hass, setup_homecast, reverse):
    client = await setup_homecast("state_current.json")
    coord = client.entry.runtime_data.coordinator
    names = ["lamp_0101", "ceiling_0101", "fan_010a"]
    if reverse:
        names.reverse()
    room = {name: {"on": False, "type": "light"} for name in names}
    state = HomecastState.from_api_response({"flat_789a": {"study_8888": room}})
    coord.data = state
    coord._build_uuid_mapping()
    home = "11111111-2222-3333-4444-55555555789A"
    device = "00000000-0000-4000-8000-000000000101"
    assert coord._resolve_device_key(home, device[:-1] + "A") == "flat_789a.study_8888.fan_010a"
    assert coord._resolve_device_key(home, device) is None
    with patch.object(coord, "async_request_refresh", new_callable=AsyncMock) as refresh:
        for _ in range(20):
            assert coord._apply_state_update(home, device, "on", 1) is None
        await hass.async_block_till_done()
        refresh.assert_awaited_once()
        assert all(not d.state["on"] for d in state.devices.values())


@pytest.mark.parametrize("invalid", [None, "", b"\xff", "-1", "0", "65536", " 80", "9.8", "１２"])
def test_unreported_ws_port(invalid):
    assert _ws_port(invalid) is None


def test_announced_ports():
    assert _ws_port(b"5678") == 5678
    assert _ws_port("65535") == 65535
    assert _discovered_origin("fe80::1", 5656) == "http://[fe80::1]:5656"
    assert _discovered_origin("mac.local", 5757) == "http://mac.local:5757"
