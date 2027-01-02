"""Credentials and personal data must not leave through redirects, errors or forms."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.migo_netatmo.api import MigoApi, MigoApiError, MigoConnectionError, auth, transport

EMAIL = "someone@example.com"


@pytest.fixture
async def servers(socket_enabled):
    """A server that redirects or fails, and the other host it redirects to."""
    received: list[str] = []

    async def other_host(request: web.Request) -> web.Response:
        received.append(await request.text())
        return web.json_response({"access_token": "other"})

    other = web.Application()
    other.router.add_route("*", "/", other_host)
    async with TestServer(other) as other_server:

        async def redirect(request: web.Request) -> web.Response:
            status = int(request.match_info["status"])
            return web.Response(status=status, headers={"Location": str(other_server.make_url("/"))})

        async def error(request: web.Request) -> web.Response:
            return web.json_response(
                {"error": {"message": f"unknown user {EMAIL}"}, "home": {"coordinates": [49.1, 2.6]}}, status=500
            )

        main = web.Application()
        main.router.add_route("*", "/redirect/{status}", redirect)
        main.router.add_route("*", "/error", error)
        async with TestServer(main) as server, aiohttp.ClientSession() as session:
            api = MigoApi(EMAIL, "fake-password", session=session)
            yield server, api, received


def _signed_in(api: MigoApi) -> None:
    api._access_token, api._refresh_token = "token", "refresh"
    api._token_expiry = datetime.now(UTC) + timedelta(hours=1)


@pytest.mark.parametrize("status", [302, 307, 308])
async def test_redirect_is_not_followed(servers, status) -> None:
    """Sign-in, refresh and requests send nothing to another host."""
    server, api, received = servers
    url = str(server.make_url(f"/redirect/{status}"))

    with patch.object(auth, "API_AUTH_URL", url):
        # Not an auth error: the password is not at fault, so it is not asked again.
        with pytest.raises(MigoConnectionError):
            await api.authenticate()
        _signed_in(api)
        with pytest.raises(MigoConnectionError):
            await api.refresh_access_token()
    _signed_in(api)
    with pytest.raises(MigoApiError, match=f"API returned {status}"):
        await api._api_request(url, {"home_id": "home"})

    assert received == []


async def test_error_body_is_redacted(servers, caplog) -> None:
    """The message on screen and the debug log carry no personal data."""
    server, api, _ = servers
    _signed_in(api)
    caplog.set_level(logging.DEBUG, logger="custom_components.migo_netatmo")

    with pytest.raises(MigoApiError) as err:
        await api._api_request(str(server.make_url("/error")), {})

    assert "unknown user" in str(err.value)
    for text in (str(err.value), caplog.text):
        assert EMAIL not in text
        assert "49.1" not in text


async def test_full_error_body_needs_the_raw_logger(servers, caplog, monkeypatch) -> None:
    """The full body stays available to those who ask for it."""
    server, api, _ = servers
    _signed_in(api)
    caplog.set_level(logging.DEBUG, logger="custom_components.migo_netatmo")
    monkeypatch.setattr(transport._RAW_LOGGER, "level", logging.DEBUG)

    with pytest.raises(MigoApiError) as err:
        await api._api_request(str(server.make_url("/error")), {})

    assert EMAIL not in str(err.value)
    assert [r.name for r in caplog.records if EMAIL in r.getMessage()] == [transport._RAW_LOGGER.name]


async def test_failed_setup_does_not_send_secrets_back(hass, mock_api) -> None:
    """The form shown again after an error keeps the username only."""
    mock_api.authenticate.side_effect = MigoConnectionError("down")
    data = {"username": EMAIL, "password": "fake-password", "client_id": "id", "client_secret": "fake-secret"}
    with patch("custom_components.migo_netatmo.config_flow.MigoApi", return_value=mock_api):
        result = await hass.config_entries.flow.async_init("migo_netatmo", context={"source": "user"}, data=data)

    assert result["errors"] == {"base": "cannot_connect"}
    suggested = {
        str(key.schema): (key.description or {}).get("suggested_value") for key in result["data_schema"].schema
    }
    assert suggested["username"] == EMAIL
    assert suggested["password"] is None
    assert suggested["client_secret"] is None
