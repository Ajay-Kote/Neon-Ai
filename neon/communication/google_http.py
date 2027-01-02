"""Internal bounded Google HTTPS transport, used only by fixed read adapters."""
import json
from time import monotonic
import httpx
from neon.communication.contracts import ConnectorError, unique_object
from neon.communication.oauth import quiet_library_logs
from neon.tools.execution import check_tool_cancellation

REVOKE_URL = "https://oauth2.googleapis.com/revoke"
MAX_RESPONSE_BYTES = 65_536
REQUEST_SECONDS = 8.0


class GoogleReadTransport:
    def __init__(self, *, transport=None, clock=monotonic):
        self._transport = transport
        self._clock = clock

    def _remaining(self, deadline):
        check_tool_cancellation()
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise ConnectorError("network")
        return min(REQUEST_SECONDS, remaining)

    def _get(self, url, token, params, deadline):
        try:
            with quiet_library_logs("httpx", "httpcore"), httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False,
                timeout=self._remaining(deadline),
            ) as client:
                with client.stream("GET", url, params=params,
                                   headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                            "Accept-Encoding": "identity"}) as response:
                    status = response.status_code
                    if status != 200:
                        code = {401: "expired", 403: "permission", 429: "rate_limit"}.get(status)
                        raise ConnectorError(code or ("network" if status >= 500 else "invalid_response"))
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise ConnectorError("invalid_response")
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=8192):
                        self._remaining(deadline)
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise ConnectorError("invalid_response")
                    self._remaining(deadline)
                    result = json.loads(data, object_pairs_hook=unique_object)
                    if not isinstance(result, dict):
                        raise ConnectorError("invalid_response")
                    return result
        except ConnectorError:
            raise
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("invalid_response") from None
        except (httpx.HTTPError, OSError):
            raise ConnectorError("network") from None

    def revoke(self, token: str, deadline: float):
        # OAuth grant revocation is explicitly separate from read operations.
        # No retry if Google may have accepted it. No token in URL.
        try:
            with quiet_library_logs("httpx", "httpcore"), httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False,
                timeout=self._remaining(deadline),
            ) as client:
                with client.stream("POST", REVOKE_URL, data={"token": token},
                                   headers={"Accept-Encoding": "identity"}) as response:
                    if response.status_code != 200:
                        raise ConnectorError("revoke_uncertain")
                    self._remaining(deadline)
        except (httpx.HTTPError, OSError, ConnectorError):
            raise ConnectorError("revoke_uncertain") from None
