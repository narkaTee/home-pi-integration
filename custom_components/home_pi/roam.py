"""Pair with a Pi Roam profile using a native sign-in invite."""

import re
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout

INVITE_PATH = "/_pi-roam/invite/"
DEFAULT_URL = "http://127.0.0.1:18799"
_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,512}")
_TARGET = re.compile(r"/w/(?:[A-Za-z0-9_-]+/)*([A-Za-z0-9_-]+)/t/([A-Za-z0-9_-]+)")
_TIMEOUT = ClientTimeout(total=10)


class PairingError(Exception):
    """Pairing failed without including credentials in the exception."""


def valid_roam_url(url: str) -> bool:
    """Allow HTTPS or loopback HTTP origins."""
    try:
        parsed = urlsplit(url)
        return (
            bool(parsed.hostname)
            and (parsed.port is None or parsed.port > 0)
            and parsed.username is None
            and parsed.password is None
            and not (parsed.path or parsed.query or parsed.fragment)
            and (
                parsed.scheme == "https"
                or (
                    parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            )
        )
    except ValueError:
        return False


def _invite_token(url: str, invite: str) -> str:
    """Extract a fragment token or use the explicitly pasted token."""
    if _TOKEN.fullmatch(invite):
        return invite
    try:
        link = urlsplit(invite)
        if (
            f"{link.scheme}://{link.netloc}" == url
            and link.path == INVITE_PATH
            and not link.query
            and _TOKEN.fullmatch(link.fragment)
        ):
            return link.fragment
    except ValueError:
        pass
    raise PairingError("invalid_invite")


async def revoke_sign_in(session: ClientSession, url: str, token: str) -> None:
    """End a pairing sign-in, when the configured Pi is reachable."""
    try:
        async with session.post(
            url + "/_pi-roam/sign-out",
            headers={"Authorization": f"Bearer {token}"},
            allow_redirects=False,
            timeout=_TIMEOUT,
        ):
            pass
    except ClientError, TimeoutError:
        pass


async def pair_profile(
    session: ClientSession, url: str, invite: str, name: str, kind: str
) -> dict[str, str]:
    """Redeem one invite and verify it points to a configured profile of this kind."""
    invite_token = _invite_token(url, invite)
    token = None
    paired = False
    try:
        async with session.post(
            url + INVITE_PATH,
            json={"token": invite_token, "name": f"Home Assistant: {name}"[:200]},
            allow_redirects=False,
            timeout=_TIMEOUT,
        ) as response:
            if response.status != 200:
                raise PairingError("invalid_invite")
            answer = await response.json()
        if not isinstance(answer, dict):
            raise PairingError("invalid_invite")
        credential = answer.get("token")
        if not isinstance(credential, str) or not _TOKEN.fullmatch(credential):
            raise PairingError("invalid_invite")
        token = credential
        target = answer.get("open")
        if not isinstance(target, str) or not (match := _TARGET.fullmatch(target)):
            raise PairingError("invalid_profile")
        workspace, profile_id = match.groups()
        async with session.get(
            f"{url}/x/home-pi/profiles/{workspace}/{profile_id}",
            headers={"Authorization": f"Bearer {token}"},
            allow_redirects=False,
            timeout=_TIMEOUT,
        ) as response:
            if response.status != 200:
                raise PairingError("invalid_profile")
            descriptor = await response.json()
        if not isinstance(descriptor, dict) or descriptor.get("kind") != kind:
            raise PairingError("wrong_profile_type")
        paired = True
        return {
            "workspace_id": workspace,
            "profile_id": profile_id,
            "roam_token": token,
        }
    except ClientError, TimeoutError, ValueError:
        raise PairingError("cannot_connect") from None
    finally:
        if token and not paired:
            await revoke_sign_in(session, url, token)
