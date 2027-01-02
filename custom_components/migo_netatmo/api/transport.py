"""Low-level HTTP transport, JSON boundary and logging helpers for the API client."""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any, Final

import aiohttp

from ..redact import REDACTED, redact
from .exceptions import MigoApiError, MigoConnectionError

_LOGGER = logging.getLogger(__name__)

# Server error bodies reach a user-facing notification and shared logs, so they
# are redacted and truncated. The full text only goes to the raw logger below.
ERROR_BODY_MAX_LENGTH: Final = 200
_EMAIL: Final = re.compile(r"[^\s@\"'<>:,;=]{1,64}@[^\s@\"'<>:,;=]{1,255}")

# Opt-in channel for unredacted payloads. A child logger inherits its parent's
# level, so checking the EFFECTIVE level here would defeat the whole point: it
# would go live the moment anyone debugs the integration normally. Only an
# explicit `custom_components.migo_netatmo.api.raw: debug` in Home Assistant's
# logger configuration sets a level on this logger itself.
#
# Hardcoded rather than derived from __name__: this exact name is documented
# in docs/troubleshooting.md, and must not change just because this code
# lives in api/transport.py rather than a flat api.py.
_RAW_LOGGER = logging.getLogger("custom_components.migo_netatmo.api.raw")


def _raw_logging_enabled() -> bool:
    """Return True only when the raw logger's own level was set explicitly."""
    return _RAW_LOGGER.level == logging.DEBUG


def _log_payload(label: str, payload: Any) -> None:
    """Log an API payload, with sensitive values redacted by default.

    The redacted form keeps the full structure, so it is still useful for
    diagnosing an undocumented backend, but the account email, the home's GPS
    coordinates, the invitation code and hardware serials come out replaced.

    Args:
        label: Human-readable description of what is being logged.
        payload: The request or response payload.
    """
    if _raw_logging_enabled():
        _RAW_LOGGER.debug("%s (raw, unredacted): %s", label, payload)
    elif _LOGGER.isEnabledFor(logging.DEBUG):
        # Guarded: redact() copies the whole payload, and this runs on every
        # poll. No point paying for it when DEBUG is off.
        _LOGGER.debug("%s: %s", label, redact(payload))


def _as_json_object(payload: object) -> dict[str, Any]:
    """Return payload as a JSON object, or raise if it is not one.

    aiohttp's response.json() is typed Any, so without this every caller would
    silently treat a JSON array or scalar as if it were a mapping. This is the
    one place the untrusted wire format becomes a typed value.

    Args:
        payload: The decoded JSON payload.

    Returns:
        The payload, as a JSON object.

    Raises:
        MigoApiError: If the payload is not a JSON object.
    """
    if not isinstance(payload, dict):
        raise MigoApiError(f"Expected a JSON object from the API, got {type(payload).__name__}")
    return payload


async def _read_json(response: aiohttp.ClientResponse) -> object:
    """Decode a response body as JSON, mapping a decode failure to MigoApiError.

    aiohttp raises ValueError (JSONDecodeError) on a body that is not valid
    JSON, and ContentTypeError (a ClientError) on a non-JSON Content-Type, for
    example an HTML error page served with a 200 status.

    Raises:
        MigoApiError: If the body is not valid JSON.
    """
    try:
        return await response.json()
    except (ValueError, aiohttp.ContentTypeError) as err:
        raise MigoApiError(f"Invalid JSON in API response: {err}") from err


def _summarise_error_body(body: str) -> str:
    """Return a short, safe form of a server error body for a user-facing error.

    The full body ends up in a Home Assistant error notification through the
    api_error translation placeholder, which gives an untrusted backend an
    arbitrary-text channel into the frontend, usable for phishing. It is also
    written to logs that users share, so personal data is redacted first. The
    complete text only goes to the opt-in raw logger.

    Args:
        body: The raw response body.

    Returns:
        The body redacted, collapsed to one line and truncated.
    """
    try:
        payload = json.loads(body)
    except ValueError, RecursionError:
        pass
    else:
        redacted = redact(payload)
        if redacted != payload:
            body = json.dumps(redacted, ensure_ascii=False)
    # Also inside a message, or in a body that is not JSON.
    body = _EMAIL.sub(REDACTED, body)
    collapsed = " ".join(body.split())
    if len(collapsed) <= ERROR_BODY_MAX_LENGTH:
        return collapsed
    return collapsed[:ERROR_BODY_MAX_LENGTH] + "..."


def _api_error(method: str, url: str, status: int, body: str) -> MigoApiError:
    """Log an error response and return the matching exception."""
    summary = _summarise_error_body(body)
    _LOGGER.debug("API error: %s %s returned %d: %s", method, url, status, summary)
    if _raw_logging_enabled():
        _RAW_LOGGER.debug("API error body (raw, unredacted): %s", body)
    return MigoApiError(f"API returned {status}: {summary}")


class TransportMixin:
    """Mixin providing the shared authenticated-request path.

    Combined into `MigoApi` alongside `AuthMixin` (token lifecycle) and the
    read/write endpoint mixins - see `api/client.py`. The attributes and
    methods declared under TYPE_CHECKING below are provided by the other
    mixins/`MigoApi.__init__` once assembled; declared here only so this
    mixin type-checks on its own.
    """

    if TYPE_CHECKING:
        _access_token: str | None
        _timeout: aiohttp.ClientTimeout

        async def _get_session(self) -> aiohttp.ClientSession: ...
        async def _ensure_token_valid(self) -> None: ...
        async def authenticate(self) -> bool: ...

    def _build_api_headers(self, use_json: bool = True) -> dict[str, str]:
        """Build headers for authenticated API requests.

        Args:
            use_json: Whether to use JSON content type.

        Returns:
            Dictionary of HTTP headers.
        """
        content_type = "application/json" if use_json else "application/x-www-form-urlencoded"
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": content_type,
            "Accept": "*/*",
        }

    async def _api_request(
        self,
        url: str,
        data: dict[str, Any] | None = None,
        method: str = "POST",
        use_json: bool = True,
    ) -> dict[str, Any]:
        """Make an authenticated API request.

        Args:
            url: The API endpoint URL.
            data: Request body data.
            method: HTTP method to use.
            use_json: If True, send data as JSON. Otherwise, form-urlencoded.

        Returns:
            The JSON response from the API.

        Raises:
            MigoApiError: If the request fails.
        """
        await self._ensure_token_valid()

        session = await self._get_session()
        headers = self._build_api_headers(use_json)

        request_kwargs: dict[str, Any] = {"headers": headers}
        if data is not None:
            if use_json:
                request_kwargs["json"] = data
            else:
                request_kwargs["data"] = data

        # Log request details
        _LOGGER.debug("API request: %s %s", method, url)
        if data is not None:
            _log_payload("API request payload", data)

        try:
            async with session.request(
                method, url, timeout=self._timeout, allow_redirects=False, **request_kwargs
            ) as response:
                # Log response status
                _LOGGER.debug("API response: %s status=%d", url, response.status)

                if response.status == 401:
                    # Token expired, refresh and retry once
                    _LOGGER.debug("Got 401, refreshing token and retrying")
                    await self.authenticate()
                    request_kwargs["headers"] = self._build_api_headers(use_json)

                    async with session.request(
                        method, url, timeout=self._timeout, allow_redirects=False, **request_kwargs
                    ) as retry_response:
                        _LOGGER.debug(
                            "API retry response: %s status=%d",
                            url,
                            retry_response.status,
                        )
                        if retry_response.status >= 300:
                            error_text = await retry_response.text()
                            raise _api_error(method, url, retry_response.status, error_text)
                        result = _as_json_object(await _read_json(retry_response))
                        _log_payload("API response data", result)
                        return result

                # The API never redirects, so a 3xx is an error and is not followed.
                if response.status >= 300:
                    error_text = await response.text()
                    raise _api_error(method, url, response.status, error_text)

                result = _as_json_object(await _read_json(response))
                _log_payload("API response data", result)
                return result

        except aiohttp.ClientResponseError as err:
            _LOGGER.debug(
                "API request failed: %s %s - status=%d message=%s",
                method,
                url,
                err.status,
                err.message,
            )
            raise MigoApiError(f"API request failed: {err}") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("API connection error: %s %s - %s", method, url, err)
            raise MigoConnectionError(f"Connection error: {err}") from err
