"""Google desktop authorization, in memory only; no refresh or token files."""

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
from time import monotonic

from neon.communication.contracts import AccessToken, ConnectorError, GMAIL_METADATA_SCOPE, GMAIL_SCOPES, CALENDAR_SCOPES, unique_object

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
MAX_CONFIG_BYTES = 16_384
MAX_TOKEN_RESPONSE_BYTES = 65_536
AUTH_TIMEOUT_SECONDS = 120
TOKEN_TIMEOUT_SECONDS = 10
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{1,200}\.apps\.googleusercontent\.com")
_CLIENT_SECRET = re.compile(r"[A-Za-z0-9_-]{1,256}")


@contextmanager
def quiet_library_logs(*prefixes):
    """Avoid private URL, request and response logs in the foreground operation.

    Do not alter NEON logging or permanently change external logger settings.
    """
    names = set(prefixes)
    names.update(name for name in tuple(logging.Logger.manager.loggerDict)
                 if any(name.startswith(prefix + ".") for prefix in prefixes))
    loggers = [(logging.getLogger(name), logging.getLogger(name).disabled) for name in names]
    try:
        for logger, _ in loggers:
            logger.disabled = True
        yield
    finally:
        for logger, old in loggers:
            logger.disabled = old


def load_client_config(path: str) -> dict:
    """Accept only a bounded, explicitly supplied Desktop OAuth registration."""
    try:
        if not isinstance(path, str) or not path or path.startswith(("\\\\", "//")):
            raise ValueError()
        source = Path(path).expanduser()
        if source.suffix.casefold() != ".json" or not source.is_file():
            raise ValueError()
        if str(source.resolve()).startswith(("\\\\", "//")):
            raise ValueError()
        with source.open("rb") as stream:
            data = stream.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise ValueError()
        raw = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(raw, dict) or set(raw) != {"installed"}:
            raise ValueError()
        client = raw["installed"]
        if (not isinstance(client, dict)
                or client.get("auth_uri") not in (AUTH_URL, "https://accounts.google.com/o/oauth2/auth")
                or client.get("token_uri") != TOKEN_URL
                or not isinstance(client.get("client_id"), str)
                or not _CLIENT_ID.fullmatch(client["client_id"])
                or not isinstance(client.get("client_secret"), str)
                or not _CLIENT_SECRET.fullmatch(client["client_secret"])):
            raise ValueError()
        # Do not allow downloaded configuration to select endpoints or add
        # arbitrary redirects, project properties, universe or token fields.
        return {"installed": {
            "client_id": client["client_id"], "client_secret": client["client_secret"],
            "auth_uri": AUTH_URL, "token_uri": TOKEN_URL,
        }}
    except (OSError, ValueError, TypeError, RuntimeError, RecursionError):
        raise ConnectorError("invalid_config") from None


def parse_grant(payload, *, expected_scopes=GMAIL_SCOPES) -> AccessToken:
    if not isinstance(payload, dict) or not isinstance(payload.get("scope"), str):
        raise ConnectorError("calendar_scope" if expected_scopes == CALENDAR_SCOPES else "scope")
    if not isinstance(payload.get("token_type"), str) or payload["token_type"].casefold() != "bearer":
        raise ConnectorError("auth")
    grant = AccessToken(payload.get("access_token"), frozenset(payload["scope"].split()),
                        payload.get("expires_in"))
    grant.validate(expected_scopes=expected_scopes)
    return grant


def authorize(config_path: str) -> AccessToken:
    return _authorize(config_path, GMAIL_SCOPES)


def authorize_calendar(config_path: str) -> AccessToken:
    return _authorize(config_path, CALENDAR_SCOPES)


def _authorize(config_path: str, expected_scopes) -> AccessToken:
    """Use Google's installed-app flow with PKCE and a loopback-only callback.

    No Google refresh token is retained, no token is pasted into chat, no
    credentials file is created, and no browser cookie is inspected.
    """
    if expected_scopes not in (GMAIL_SCOPES, CALENDAR_SCOPES):
        raise ConnectorError("scope")
    config = load_client_config(config_path)
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        raise ConnectorError("unavailable") from None

    flow = None
    raw_grant = None
    received_at = None
    exchange_attempted = False
    try:
        with quiet_library_logs("google_auth_oauthlib", "requests_oauthlib", "oauthlib", "urllib3"):
            flow = InstalledAppFlow.from_client_config(
                config, scopes=sorted(expected_scopes), autogenerate_code_verifier=True,
            )
            session = flow.oauth2session
            session.trust_env = False  # no proxy environment or netrc credentials
            original = session.request

            def fixed_token_request(method, url, **kwargs):
                nonlocal raw_grant, received_at, exchange_attempted
                if method.upper() != "POST" or url != TOKEN_URL or exchange_attempted:
                    raise ConnectorError("auth")
                exchange_attempted = True
                kwargs.update(timeout=TOKEN_TIMEOUT_SECONDS, allow_redirects=False, stream=True)
                kwargs["headers"] = {**(kwargs.get("headers") or {}), "Accept-Encoding": "identity"}
                deadline = monotonic() + TOKEN_TIMEOUT_SECONDS
                with original(method, url, **kwargs) as response:
                    if (response.status_code != 200
                            or response.headers.get("Content-Encoding", "identity").lower() != "identity"):
                        raise ConnectorError("auth")
                    chunks = bytearray()
                    for chunk in response.iter_content(chunk_size=8192):
                        chunks.extend(chunk)
                        if len(chunks) > MAX_TOKEN_RESPONSE_BYTES or monotonic() >= deadline:
                            raise ConnectorError("auth")
                    if monotonic() >= deadline:
                        raise ConnectorError("auth")
                    raw_grant = parse_grant(json.loads(chunks, object_pairs_hook=unique_object), expected_scopes=expected_scopes)
                    received_at = monotonic()
                    # The OAuth library still validates the token response.
                    # Populate the already-buffered body without another read.
                    response._content = bytes(chunks)
                    response._content_consumed = True
                    return response

            session.request = fixed_token_request
            credentials = flow.run_local_server(
                host="127.0.0.1", bind_addr="127.0.0.1", port=0,
                timeout_seconds=AUTH_TIMEOUT_SECONDS, open_browser=True,
                authorization_prompt_message=None,
                success_message="Return to NEON to verify the account. You may close this tab.",
                access_type="online", include_granted_scopes="false", prompt="select_account",
            )
            if raw_grant is None or received_at is None or credentials.token != raw_grant.value:
                raise ConnectorError("auth")
            # The browser and token exchange do not extend the access lifetime.
            remaining = raw_grant.expires_in - (monotonic() - received_at)
            grant = AccessToken(raw_grant.value, raw_grant.scopes, remaining)
            grant.validate(expected_scopes=expected_scopes)
            return grant
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError("auth") from None
    finally:
        if flow is not None:
            # OAuth library objects are local; discard the entire session,
            # including any unexpected refresh token, even on rejection.
            try:
                flow.oauth2session.token = {}
                flow.oauth2session.close()
            except Exception:
                # Never relay an SDK exception containing secret material.
                pass
