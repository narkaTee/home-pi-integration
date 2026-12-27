"""Check the Home Pi backend without opening a session."""

from aiohttp import ClientError, ClientSession, ClientTimeout

CONNECTION_PATH = "/api/connection"
_PROTOCOL_HEADER = "X-Home-Pi-Session-Protocol"
_TIMEOUT = ClientTimeout(total=5)


class ConnectionCheckError(Exception):
    """Report a connection error without including credentials."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def validate_connection(
    session: ClientSession, url: str, bridge_token: str
) -> None:
    """Identify Home Pi before verifying an optional bridge token."""
    try:
        async with session.get(
            url + CONNECTION_PATH, allow_redirects=False, timeout=_TIMEOUT
        ) as response:
            if response.status >= 500:
                raise ConnectionCheckError("cannot_connect")
            if response.status != 204 or response.headers.get(_PROTOCOL_HEADER) != "1":
                raise ConnectionCheckError("wrong_service")

        if not bridge_token:
            return

        if "\r" in bridge_token or "\n" in bridge_token:
            raise ConnectionCheckError("invalid_bridge_token")

        async with session.get(
            url + CONNECTION_PATH,
            headers={"Authorization": f"Bearer {bridge_token}"},
            allow_redirects=False,
            timeout=_TIMEOUT,
        ) as response:
            if response.status >= 500:
                raise ConnectionCheckError("cannot_connect")
            if response.headers.get(_PROTOCOL_HEADER) != "1":
                raise ConnectionCheckError("wrong_service")
            if response.status == 403 or (
                response.status == 204
                and response.headers.get("X-Home-Pi-Assist-Bridge") != "verified"
            ):
                raise ConnectionCheckError("invalid_bridge_token")
            if response.status != 204:
                raise ConnectionCheckError("wrong_service")
    except ClientError, TimeoutError:
        raise ConnectionCheckError("cannot_connect") from None
