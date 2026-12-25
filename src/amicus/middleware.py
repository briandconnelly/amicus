"""FastMCP middlewares: connection log, schema dialect, semantic isError, the invalid_arguments
envelope at the call boundary, and the JSON-RPC error.data envelope for resource reads."""

from __future__ import annotations

import copy
import unicodedata
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastmcp.exceptions import (
    DisabledError,
    FastMCPError,
    NotFoundError,
    ResourceError,
    ToolError,
)
from fastmcp.exceptions import ValidationError as FastMCPValidationError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import ToolResult
from mcp import MCPError
from mcp.types import INTERNAL_ERROR, INVALID_PARAMS
from mcp.types.version import MODERN_PROTOCOL_VERSIONS
from pydantic import ValidationError

from amicus import obs
from amicus.errors import make_error, serialize_error, serialize_error_info
from amicus.schemas.envelope import ErrorResult, InvalidArgument, Meta
from amicus.schemas.fingerprint import JSON_SCHEMA_DIALECT
from amicus.sdk.core import redaction

if TYPE_CHECKING:  # pragma: no cover
    from fastmcp import FastMCP

    from amicus.config import Settings

MAX_INVALID_ARGS = 25
MAX_ARG_REASON_LEN = 300
MAX_ARG_FIELD_LEN = 128
WITHHELD_FIELD = "<withheld>"
_MISSING_TYPES = frozenset({"missing", "missing_argument"})
# A capped short-text field and where its longer material belongs (issue #268). Only a
# scalar failure of the field itself on a tool that declares the alternative gets the hint.
_LONG_TEXT_ALTERNATIVE = {"focus": "extra_context"}
RESOURCE_NOT_FOUND_HANDSHAKE = -32002
RESOURCE_NOT_FOUND_MODERN = INVALID_PARAMS
TASKS_EXTENSION_ID = "io.modelcontextprotocol/tasks"

# Bound on a client-controlled field (declared name/version, negotiated protocol, or the
# requested tool name) before it reaches the connection-log line. Generous for any real
# value in these fields, tight enough that a client cannot flood a log record.
MAX_LOGGED_FIELD_CHARS = 200


def _safe_logged_field(text: str) -> str:
    """Sanitize one client-controlled field for the connection-log line. `sanitize_echo`
    deletes every Cc control code point — newlines included — before redacting, which is
    what stops a value like ``"claude-code\\n2026-... DEBUG ...: tools/call ..."`` from
    splitting into what looks like a second, forged log record; the length bound (applied
    AFTER sanitizing, per that function's own contract) stops an unbounded value from
    flooding the log instead."""
    return redaction.sanitize_echo(text)[:MAX_LOGGED_FIELD_CHARS]


def _has_control_char(text: str) -> bool:
    return any(unicodedata.category(c) == "Cc" for c in text)


def _loc_is_withheld(loc: tuple[object, ...]) -> bool:
    return any(isinstance(c, str) and _has_control_char(c) for c in loc)


def format_loc(loc: tuple[object, ...]) -> str:
    """A stable accessor path for a pydantic loc; withheld when it carries a control char."""
    if _loc_is_withheld(loc):
        return WITHHELD_FIELD
    out = ""
    for component in loc:
        if isinstance(component, int):
            out += f"[{component}]"
        elif out:
            out += f".{component}"
        else:
            out = str(component)
    if len(out) > MAX_ARG_FIELD_LEN:
        out = out[:MAX_ARG_FIELD_LEN] + "…"
    return out or "<arguments>"


def _enum_for_property(prop: Any, *, element: bool = False) -> list[str] | None:
    if not isinstance(prop, dict):
        return None
    branches = [prop, *(b for b in prop.get("anyOf", []) if isinstance(b, dict))]
    for branch in branches:
        node = branch.get("items") if element else branch
        if not isinstance(node, dict):
            continue
        enum = node.get("enum")
        if isinstance(enum, list):
            return [str(v) for v in enum]
    return None


def _object_properties(prop: Any) -> dict[str, Any] | None:
    if not isinstance(prop, dict):
        return None
    for branch in [prop, *(b for b in prop.get("anyOf", []) if isinstance(b, dict))]:
        props = branch.get("properties")
        if isinstance(props, dict):
            return props
    return None


def _echoable(value: object, prop: Any) -> bool:
    """A value whose own domain proves it safe to repeat ([6.offending-value]): null, a
    bool, a number, a member of the parameter's published enum, or an object of those. Any
    other string can be a mispasted secret, or a prompt input (rule 18)."""
    if value is None or isinstance(value, (bool, int, float)):
        return True
    if isinstance(value, str):
        return value in (_enum_for_property(prop) or ())
    if isinstance(value, dict):
        nested = _object_properties(prop) or {}
        return all(_echoable(v, nested.get(k)) for k, v in value.items())
    return False


def corrected_arguments(
    errors: list[Any], arguments: object, property_schemas: dict[str, Any]
) -> dict[str, Any] | None:
    """The corrected call's arguments when dropping the unknown keys is the ONLY correction
    ([6.repair-intent], issue #42): every error is an unknown key the caller actually sent,
    and every surviving value is `_echoable`. A free-form survivor (a prompt input, a path,
    an idempotency_key) can be neither repeated nor dropped without changing the call, so
    it suppresses the arguments. None whenever the correction is not unique."""
    if not isinstance(arguments, dict) or not errors:
        return None
    fixed = copy.deepcopy(arguments)
    for err in errors:
        loc = tuple(err.get("loc") or ())
        if err.get("type") not in obs.EXTRA_ARGUMENT_TYPES or not loc:
            return None
        if not all(isinstance(c, str) for c in loc):
            return None
        parent: object = fixed
        for component in loc[:-1]:
            parent = parent.get(component) if isinstance(parent, dict) else None
        if not isinstance(parent, dict) or loc[-1] not in parent:
            return None
        del parent[loc[-1]]
    if not all(_echoable(v, property_schemas.get(k)) for k, v in fixed.items()):
        return None
    return fixed


def _long_text_hints(errors: list[Any], param_names: set[str]) -> list[str]:
    hints: list[str] = []
    for field, alternative in _LONG_TEXT_ALTERNATIVE.items():
        if alternative not in param_names:
            continue
        for err in errors:
            if err.get("type") != "string_too_long" or tuple(err.get("loc") or ()) != (field,):
                continue
            limit = (err.get("ctx") or {}).get("max_length")
            cap = f" (at most {limit} characters)" if type(limit) is int else ""
            hints.append(
                f"keep {field} to a short concern{cap} and move the supporting detail to "
                f"{alternative}"
            )
            break
    return hints


def _backend_literal_offers_pi(errors: list[Any], property_schemas: dict[str, Any]) -> bool:
    """True when `backend` got an unknown value on a tool whose backend enum includes pi,
    the harness that runs other providers' models."""
    if not any(
        err.get("type") == "literal_error" and tuple(err.get("loc") or ())[:1] == ("backend",)
        for err in errors
    ):
        return False
    return "pi" in (_enum_for_property(property_schemas.get("backend"), element=False) or [])


def invalid_arguments_envelope(
    tool_name: str,
    *,
    param_names: set[str],
    property_schemas: dict[str, Any],
    errors: list[Any],
    meta: Meta,
    arguments: object = None,
) -> dict[str, Any] | None:
    """The `invalid_arguments` envelope for a pydantic argument ValidationError, or None
    when the errors are not request-argument failures (re-raise those untouched).
    `arguments` is the call as received; the repair carries its corrected form only when
    `corrected_arguments` finds the correction unique."""
    for err in errors:
        loc = err.get("loc") or ()
        is_extra = err.get("type") in obs.EXTRA_ARGUMENT_TYPES
        if not is_extra and not (loc and str(loc[0]) in param_names):
            return None
    total = len(errors)
    items: list[InvalidArgument] = []
    for err in errors[:MAX_INVALID_ARGS]:
        loc = tuple(err.get("loc") or ())
        indexed = len(loc) > 1 and isinstance(loc[1], int)
        allowed = (
            _enum_for_property(property_schemas.get(str(loc[0])), element=indexed) if loc else None
        )
        items.append(
            InvalidArgument(
                field=format_loc(loc),
                reason=str(err.get("msg", ""))[:MAX_ARG_REASON_LEN],
                allowed_values=allowed,
                field_withheld=_loc_is_withheld(loc),
            )
        )
    first = items[0]
    shown = f" (showing {len(items)} of {total})" if total > len(items) else ""
    safe_field = redaction.sanitize_echo(first.field)
    message = f"{tool_name}: {total} invalid argument(s){shown}: {safe_field} — {first.reason}"
    types = {err.get("type") for err in errors}
    hints: list[str] = []
    if types & obs.EXTRA_ARGUMENT_TYPES:
        hints.append("remove the unknown argument(s)")
    if types & _MISSING_TYPES:
        hints.append("provide the required argument(s)")
    if "literal_error" in types:
        hints.append("use one of the field's allowed_values")
        if _backend_literal_offers_pi(errors, property_schemas):
            hints.append(
                "backend names a harness, not a model: for another provider's model, find its "
                'provider/id with amicus_models(backend="pi") and call with backend="pi" and '
                "that model"
            )
    if "string_too_long" in types:
        hints.append("supply each over-long string within its field's maxLength")
        hints.extend(_long_text_hints(errors, param_names))
    detail = f" — {'; '.join(hints)}" if hints else ""
    alternative = (
        f"Correct the argument(s) first{detail}. Consult each tool's inputSchema "
        "(tools/list) or call amicus_capabilities for the parameters and accepted values, "
        "then retry."
    )
    return serialize_error(
        ErrorResult(
            error=make_error(
                "invalid_arguments",
                message[:300],
                repair_tool=tool_name,
                failing_tool=tool_name,
                repair_arguments=corrected_arguments(errors, arguments, property_schemas),
                repair_alternative=alternative,
                invalid_arguments=items,
            ),
            meta=meta,
        )
    )


def connection_facts(context: object) -> dict[str, Any]:
    """What a tool call's connection negotiated: the protocol version, the client's
    declared name and version (both protocol eras carry these) and whether the client
    declared the tasks extension for this request. Every read is defensive: an in-memory
    client, a legacy session and a sessionless request each lack some of these.

    The protocol, client name and client version are all client-controlled — sanitized
    and length-bounded (`_safe_logged_field`) before being returned, since this dict's
    values are formatted straight into the connection-log line."""
    fastmcp_context = getattr(context, "fastmcp_context", None)
    request_context = getattr(fastmcp_context, "request_context", None)
    version = getattr(request_context, "protocol_version", None)
    session = None
    if fastmcp_context is not None:
        try:
            session = fastmcp_context.session
        except RuntimeError:
            session = None
    params = getattr(session, "client_params", None)
    # `client_info` on the MCP SDK v2; `clientInfo` is the pre-v2 alias (see Task 2's fix).
    info = getattr(params, "client_info", None) or getattr(params, "clientInfo", None)
    name = getattr(info, "name", None)
    client_version = getattr(info, "version", None)
    tasks = False
    if fastmcp_context is not None:
        try:
            tasks = fastmcp_context.client_extension_settings(TASKS_EXTENSION_ID) is not None
        except Exception:
            tasks = False
    return {
        "protocol": _safe_logged_field(str(version)) if version else "unknown",
        "client": _safe_logged_field(name) if isinstance(name, str) and name else "unknown",
        "client_version": (
            _safe_logged_field(client_version)
            if isinstance(client_version, str) and client_version
            else "unknown"
        ),
        "tasks": tasks,
    }


class ConnectionLogMiddleware(Middleware):
    """One DEBUG line per tool call naming what the connection negotiated. The line carries
    the tool NAME and connection facts only, never an argument (AGENTS.md rule 18); it is
    the instrument behind the host captures under docs/host-captures/ (M5). The tool name
    is client-controlled (it comes off the incoming tools/call request, ahead of any
    dispatch validation), so it is sanitized and length-bounded the same as the
    connection facts before it reaches the log line."""

    async def on_call_tool(self, context, call_next):  # type: ignore[no-untyped-def]
        facts = connection_facts(context)
        raw_name = getattr(getattr(context, "message", None), "name", None)
        tool_name = _safe_logged_field(str(raw_name)) if raw_name else "?"
        obs.get_logger(__name__).debug(
            "tools/call %s: protocol=%s client=%s/%s tasks_negotiated=%s",
            tool_name,
            facts["protocol"],
            facts["client"],
            facts["client_version"],
            facts["tasks"],
        )
        return await call_next(context)


class InputSchemaDialectMiddleware(Middleware):
    """Stamp the JSON Schema dialect onto every tool's input schema ([3.dialect]).

    Returns COPIES, never mutating the registry's own `Tool.parameters` dict in place:
    an in-place stamp would leak into every other reader of that shared object (e.g.
    `surface.surface_records`'s `run_middleware=False` dump), making the visible schema
    depend on whether a middleware-driven `tools/list` happened to run first."""

    async def on_list_tools(self, context, call_next):  # type: ignore[no-untyped-def]
        tools = await call_next(context)
        return [
            tool.model_copy(
                update={"parameters": {**tool.parameters, "$schema": JSON_SCHEMA_DIALECT}}
            )
            if tool.parameters is not None
            else tool
            for tool in tools
        ]


# The fixed envelope the boundary returns when even building the normal one fails; it
# carries no request_id because minting one is part of what may have failed.
_FALLBACK_ENVELOPE: dict[str, Any] = {
    "ok": False,
    "error": {
        "code": "internal_error",
        "message": "tool call failed unexpectedly",
        "backend": None,
        "temporary": True,
        "retry_after_ms": None,
    },
    "meta": {},
}


_DELIBERATE_ERRORS = (FastMCPError, NotFoundError, DisabledError, MCPError, ValidationError)


class UnexpectedErrorMiddleware(Middleware):
    """The outermost tools/call boundary (#502). An exception the per-tool guard cannot
    see would otherwise leave amicus without its envelope:

    - one raised by another middleware reaches the MCP runner, which answers with a bare
      "Internal server error" and no request_id;
    - one raised while FastMCP converts the handler's result is wrapped by FastMCP in a
      ToolError whose message carries the exception's text.

    Both become the documented internal_error envelope. A ToolError is unwrapped only when
    its cause is such an unexpected exception; one FastMCP raised for its own reasons, and
    every other deliberate error (unknown tool, MCPError, either ValidationError), passes
    through untouched, as do cancellation and other BaseExceptions. Neither the reply nor
    the log carries the exception's text, which may hold a prompt input (AGENTS.md rule
    18), and the log carries no client-supplied tool name."""

    async def on_call_tool(self, context, call_next):  # type: ignore[no-untyped-def]
        try:
            return await call_next(context)
        except ToolError as exc:
            cause = exc.__cause__
            if not isinstance(cause, Exception) or isinstance(cause, _DELIBERATE_ERRORS):
                raise
            return _unexpected_error_result(cause)
        except _DELIBERATE_ERRORS:
            raise
        except Exception as exc:
            return _unexpected_error_result(exc)


def _unexpected_error_result(exc: Exception) -> ToolResult:
    try:
        kind = obs.safe_type_name(exc)
        obs.get_logger(__name__).error(
            "tools/call failed outside the tool guard: %s", kind, exc_info=exc
        )
        envelope = serialize_error(
            ErrorResult(
                error=make_error("internal_error", f"tool call failed unexpectedly: {kind}"),
                meta=Meta(),
            )
        )
    except Exception:
        envelope = copy.deepcopy(_FALLBACK_ENVELOPE)
    return ToolResult(structured_content=envelope, is_error=True)


class SemanticErrorMiddleware(Middleware):
    """An `ok: false` envelope is an MCP `isError: true` result ([6.tool-errors]).

    Safety net for the foreground path only. A task-augmented call (`fastmcp[tasks]`,
    ADR 0004) intercepts `tools/call` before this middleware's `call_next` reaches the
    tool body and returns a `CreateTaskResult` instead of a `ToolResult`, and the eventual
    task result never re-enters this middleware (the worker invokes the tool directly), so
    the flip an agent relies on is produced by the tool itself: `tools._guard.as_tool_result`
    returns an `is_error` `ToolResult` for every `ok: false` envelope on both paths (M5).
    """

    async def on_call_tool(self, context, call_next):  # type: ignore[no-untyped-def]
        result = await call_next(context)
        if not isinstance(result, ToolResult):
            return result
        sc = result.structured_content
        if isinstance(sc, dict) and sc.get("ok") is False:
            result.is_error = True
        return result


class ValidationEnvelopeMiddleware(Middleware):
    """Re-emit a call-boundary argument ValidationError as the documented envelope."""

    def __init__(self, app: FastMCP, settings: Settings) -> None:
        self._app = app
        self._settings = settings

    async def on_call_tool(self, context, call_next):  # type: ignore[no-untyped-def]
        try:
            return await call_next(context)
        except (ValidationError, FastMCPValidationError) as exc:
            cause = exc if isinstance(exc, ValidationError) else exc.__cause__
            if not isinstance(cause, ValidationError):
                raise
            name = context.message.name
            try:
                tool = await self._app.get_tool(name)
                params = tool.parameters if tool is not None else None
                props = params.get("properties", {}) if params else {}
            except Exception:
                raise exc from None
            envelope = invalid_arguments_envelope(
                name,
                param_names=set(props),
                property_schemas=props,
                errors=cause.errors(),
                # No deadline applies to a call refused before its handler ran (#447).
                meta=Meta(),
                arguments=getattr(context.message, "arguments", None),
            )
            if envelope is None:
                raise
            return ToolResult(structured_content=envelope, is_error=True)


def resource_not_found_code(context: object) -> int:
    """-32002 on a handshake-era connection, -32602 on a modern one (SEP-2164); the
    handshake value without positive evidence of a modern connection."""
    fastmcp_context = getattr(context, "fastmcp_context", None)
    request_context = getattr(fastmcp_context, "request_context", None)
    version = getattr(request_context, "protocol_version", None)
    if version in MODERN_PROTOCOL_VERSIONS:
        return RESOURCE_NOT_FOUND_MODERN
    return RESOURCE_NOT_FOUND_HANDSHAKE


def resource_error(
    code: str, mcp_code: int, message: str, resource_uri: str | None, **repair: Any
) -> MCPError:
    """Build the §6 JSON-RPC envelope for a resource-read failure, with code/message
    renamed machine_code/human_message ([6.rename]). Shared by ResourceErrorMiddleware
    (a read failure it observes) and any resource/template handler that needs to raise
    the same envelope itself — a handler-raised `MCPError` passes through both FastMCP's
    own read_resource and this middleware unmodified, unlike `NotFoundError` (which does
    not subclass FastMCPError and gets masked into a generic ResourceError first). `repair`
    is `make_error`'s repair_* keywords, for a handler whose failure has a better repair
    than the code's table entry."""
    info = make_error(code, message, **repair)
    info.resource_uri = resource_uri
    info.request_id = uuid4().hex
    data = serialize_error_info(info)
    data["machine_code"] = data.pop("code")
    data["human_message"] = data.pop("message")
    return MCPError(code=mcp_code, message=message, data=data)


class ResourceErrorMiddleware(Middleware):
    """Carry the §6 envelope in a resource-read failure's JSON-RPC error.data, with
    code/message renamed machine_code/human_message ([6.rename])."""

    async def on_read_resource(self, context, call_next):  # type: ignore[no-untyped-def]
        message = getattr(context, "message", None)
        uri = str(getattr(message, "uri", "") or "") or None
        try:
            return await call_next(context)
        except (NotFoundError, DisabledError) as exc:
            raise resource_error(
                "resource_not_found", resource_not_found_code(context), "Resource not found.", uri
            ) from exc
        except ResourceError as exc:
            raise resource_error(
                "internal_error", INTERNAL_ERROR, "Resource read failed.", uri
            ) from exc
