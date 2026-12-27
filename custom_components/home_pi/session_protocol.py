"""Types and validators for the original Home Pi session socket."""

from typing import Literal, NotRequired, TypedDict, TypeGuard

from homeassistant.util.json import JsonObjectType, JsonValueType
from jsonschema import Draft7Validator

from .session_schema import SESSION_SCHEMA


class TurnImage(TypedDict):
    mimeType: str
    data: str


class AssistToolDefinition(TypedDict):
    name: str
    description: str
    parameters: dict[str, object]


class AssistToolOffer(TypedDict):
    prompt: str
    tools: list[AssistToolDefinition]


class AssistToolResult(TypedDict):
    data: JsonObjectType
    error: bool


class CreateCommand(TypedDict):
    op: Literal["create"]


class AttachCommand(TypedDict):
    op: Literal["attach"]
    sessionId: str


class ImageCommand(TypedDict):
    op: Literal["generate_image"]
    text: str
    images: NotRequired[list[TurnImage]]


class TurnCommand(TypedDict):
    op: Literal["turn"]
    sessionId: str
    text: str
    images: NotRequired[list[TurnImage]]
    systemPrompt: NotRequired[str]
    assist: NotRequired[AssistToolOffer]


class ToolResultCommand(TypedDict):
    op: Literal["tool_result"]
    sessionId: str
    turnId: str
    callId: str
    result: AssistToolResult


type SessionCommand = (
    CreateCommand | AttachCommand | ImageCommand | TurnCommand | ToolResultCommand
)


class SuccessResponse(TypedDict):
    kind: Literal["response"]
    id: str
    ok: Literal[True]
    result: NotRequired[JsonValueType]


class ErrorResponse(TypedDict):
    kind: Literal["response"]
    id: str | None
    ok: Literal[False]
    error: str
    detail: NotRequired[str]


type Response = SuccessResponse | ErrorResponse


class EventFrame(TypedDict):
    kind: Literal["event"]
    type: str
    profileId: str
    sessionId: NotRequired[str]
    event: NotRequired[JsonValueType]


class ToolCallFrame(TypedDict):
    kind: Literal["tool_call"]
    profileId: str
    sessionId: str
    turnId: str
    callId: str
    name: str
    arguments: JsonObjectType


type ServerFrame = Response | EventFrame | ToolCallFrame


class TurnOutcome(TypedDict):
    status: Literal["completed", "failed", "aborted"]
    error: NotRequired[str]


class TextDelta(TypedDict):
    type: str
    delta: NotRequired[str]


class MessageBlock(TypedDict):
    type: str
    text: NotRequired[str]


class Message(TypedDict):
    role: str
    content: NotRequired[str | list[MessageBlock]]
    stopReason: NotRequired[str]


class PiEvent(TypedDict):
    type: str
    assistantMessageEvent: NotRequired[TextDelta]
    message: NotRequired[Message]


def _validator(name: str) -> Draft7Validator:
    return Draft7Validator({**SESSION_SCHEMA, "$ref": f"#/definitions/{name}"})


_COMMAND = _validator("SessionCommand")
_FRAME = _validator("SessionServerFrame")
_OUTCOME = _validator("SessionTurnOutcome")
_PI_EVENT = _validator("SessionPiEvent")
_ID = _validator("SessionId")


def is_session_command(value: object) -> bool:
    """Validate a complete wire command, including its request and profile IDs."""
    return isinstance(value, dict) and _COMMAND.is_valid(value)


def is_server_frame(value: JsonValueType) -> TypeGuard[ServerFrame]:
    """Validate an incoming session socket frame."""
    return _FRAME.is_valid(value)


def is_turn_outcome(value: JsonValueType) -> TypeGuard[TurnOutcome]:
    """Validate a completion event payload."""
    return _OUTCOME.is_valid(value)


def is_pi_event(value: JsonValueType) -> TypeGuard[PiEvent]:
    """Validate a Pi event and the stream payloads the client consumes."""
    return _PI_EVENT.is_valid(value)


def is_session_id(value: object) -> TypeGuard[str]:
    """Validate a profile or session identifier."""
    return isinstance(value, str) and _ID.is_valid(value)
