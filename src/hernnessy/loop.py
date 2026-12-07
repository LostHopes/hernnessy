"""Agent loop (FR-1..FR-4, FR-19..FR-21): turn execution, streaming,
cancellation, guards/retries, permission-gated tools, subagent delegation.

The runner is UI-independent: it emits typed events and awaits an approval
callback. The Textual app renders events and answers approvals via a modal.
A denied action's refusal is fed back to the model in the same turn (AC-34).
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx

from hernnessy.config import (
    LoadedSettings,
    ProviderProfile,
    Settings,
    save_remembered,
)
from hernnessy.permissions import Decision, Rule, describe, evaluate, intersect
from hernnessy.provider import (
    ProviderError,
    StreamDone,
    TextDelta,
    ToolCallDelta,
    redact,
    stream_chat,
    to_wire,
)
from hernnessy.sessions import Session, SessionStore
from hernnessy.subagents import SubagentDef
from hernnessy.tools import (
    Tool,
    ToolContext,
    ToolError,
    default_tools,
    tool_schemas,
    tool_summary,
    truncate_output,
)

SYSTEM_PROMPT = (
    "You are Hernnessy, a coding agent working in the user's workspace. "
    "Use the available tools to read and change code and run commands. "
    "Prefer reading files before editing them. Tool results may be "
    "truncated; adjust your requests accordingly."
)

EmitFn = Callable[[Any], Awaitable[None] | None]
ApproveFn = Callable[["ApprovalRequest"], Awaitable[str]]  # once | always | deny
DebugFn = Callable[[str], None]


# -- events emitted to the UI ----------------------------------------------


@dataclass(frozen=True)
class StatusChanged:
    activity: str
    detail: str = ""


@dataclass(frozen=True)
class StreamTextDelta:
    text: str


@dataclass(frozen=True)
class ToolBlockStarted:
    call_id: str
    name: str
    summary: str


@dataclass(frozen=True)
class ToolOutputDelta:
    call_id: str
    text: str


@dataclass(frozen=True)
class ToolBlockFinished:
    call_id: str
    status: str  # done | error | denied | interrupted
    output: str


@dataclass(frozen=True)
class Notice:
    text: str


@dataclass(frozen=True)
class ErrorBlock:
    text: str


@dataclass(frozen=True)
class TurnFinished:
    outcome: str  # done | aborted | error | blocked | max_iterations


@dataclass(frozen=True)
class ApprovalRequest:
    tool_name: str
    args: dict
    detail: str
    meta: str
    requested_by: str


def _delegate_tool() -> Tool:
    async def _stub(ctx: ToolContext, args: dict, emit: Any) -> str:
        raise ToolError("delegate is handled by the runner")

    return Tool(
        name="delegate",
        description=(
            "Delegate a self-contained task to a named subagent with fresh "
            "context. Returns the subagent's final answer."
        ),
        parameters={
            "type": "object",
            "properties": {
                "agent": {"type": "string"},
                "task": {"type": "string"},
            },
            "required": ["agent", "task"],
            "additionalProperties": False,
        },
        kind="read",
        handler=_stub,
    )


def _norm_candidates(raw: str, workspace: Path) -> list[str]:
    """Relative-when-inside + absolute spellings of a path, for rule matching."""
    p = Path(raw)
    resolved = (p if p.is_absolute() else workspace / p).resolve()
    try:
        rel = resolved.relative_to(workspace.resolve())
        return [rel.as_posix(), str(resolved)]
    except ValueError:
        return [str(resolved)]


def _resource_candidates(name: str, args: dict, workspace: Path) -> list[str]:
    if name == "shell":
        return [str(args.get("command", ""))]
    if name == "delegate":
        return [str(args.get("agent", ""))]
    if name == "glob":
        return [str(args.get("pattern", "")).removeprefix("./")]
    return _norm_candidates(str(args.get("path", ".")), workspace)


def _resolved_outside(name: str, args: dict, workspace: Path) -> bool:
    if name in ("shell", "delegate", "glob"):
        return False
    raw = str(args.get("path", "."))
    p = Path(raw)
    resolved = (p if p.is_absolute() else workspace / p).resolve()
    try:
        resolved.relative_to(workspace.resolve())
        return False
    except ValueError:
        return True


def _preview(text: str, limit: int = 20000) -> str:
    if len(text) <= limit:
        return text
    kept_lines = text[:limit].splitlines()
    omitted = len(text.splitlines()) - len(kept_lines)
    return (
        "\n".join(kept_lines) + f"\n… preview truncated — {omitted} more lines; "
        "full action runs only if approved"
    )


def _build_detail(name: str, args: dict, workspace: Path, limit: int) -> str:
    if name == "shell":
        return _preview(f"cwd: {workspace}\n{args.get('command', '')}", limit)
    if name == "write_file":
        return _preview(f"{args.get('path', '')}\n{args.get('content', '')}", limit)
    if name == "edit_file":
        old_lines = str(args.get("old", "")).splitlines()
        new_lines = str(args.get("new", "")).splitlines()
        body = [f"{args.get('path', '')}"]
        body += [f"- {line}" for line in old_lines]
        body += [f"+ {line}" for line in new_lines]
        return _preview("\n".join(body), limit)
    return _preview(f"{name} {json.dumps(args, ensure_ascii=False)}", limit)


def _estimate_tokens(wire: list[dict]) -> int:
    return sum(len(json.dumps(m)) for m in wire) // 4 + 4 * len(wire)


class Runner:
    """Runs turns against one settings/tool/rule configuration."""

    def __init__(
        self,
        loaded: LoadedSettings,
        store: SessionStore,
        tools: dict[str, Tool] | None = None,
        definitions: dict[str, SubagentDef] | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        debug: DebugFn | None = None,
    ) -> None:
        self.loaded = loaded
        self.store = store
        self.tools = tools if tools is not None else default_tools()
        self.definitions = definitions or {}
        self.rules: list[Rule] = list(loaded.effective_rules)
        self.transport = transport
        self.debug = debug
        self.workspace = self.settings.resolved_workspace(Path.cwd())
        self._semaphore = asyncio.Semaphore(max(1, self.settings.subagent_concurrency))

    @property
    def settings(self) -> Settings:
        return self.loaded.settings

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _uncancel() -> None:
        task = asyncio.current_task()
        if task is not None:
            task.uncancel()

    def _log(self, line: str) -> None:
        if self.debug is not None:
            self.debug(line)

    def available_tools(
        self, *, depth: int, definition: SubagentDef | None = None
    ) -> dict[str, Tool]:
        enabled = self.settings.enabled_tools
        out = {
            name: tool for name, tool in self.tools.items() if enabled.get(name, True)
        }
        if depth == 0 and enabled.get("delegate", True):
            out["delegate"] = _delegate_tool()
        if definition is not None and definition.tools is not None:
            allowed = set(definition.tools)
            out = {n: t for n, t in out.items() if n in allowed}
        return out

    def _profile_and_key(
        self, model_override: str | None = None
    ) -> tuple[ProviderProfile | None, str | None, str | None]:
        profile = self.settings.active()
        if profile is None:
            return None, None, "! No provider profile configured. Open Settings."
        if model_override:
            profile = dataclasses.replace(profile, model=model_override)
        if not profile.base_url.strip():
            return (
                profile,
                None,
                (
                    f"! ERROR no base_url configured for profile {profile.name} — "
                    "set it in Settings."
                ),
            )
        key = os.environ.get(profile.api_key_env) if profile.api_key_env else None
        if not key:
            return (
                profile,
                None,
                (
                    f"! ERROR missing API key — environment variable "
                    f"{profile.api_key_env or '(unset)'} is not set. "
                    "Export it and use Settings to fix api_key_env."
                ),
            )
        return profile, key, None

    async def _emit(self, emit: EmitFn, event: Any) -> None:
        result = emit(event)
        if asyncio.iscoroutine(result):
            await result

    def _evaluate(
        self,
        tool: str,
        resource: str | Sequence[str],
        *,
        depth: int,
        child_rules: tuple[Rule, ...],
        tool_kind: str | None = None,
    ) -> Decision:
        parent = evaluate(
            tool,
            resource,
            self.rules,
            workspace_root=self.workspace,
            tool_kind=tool_kind,
        )
        if depth == 0:
            return parent
        child = evaluate(
            tool, resource, list(child_rules), neutral_default=True, tool_kind=tool_kind
        )
        effect = intersect(parent.effect, child.effect)
        # Attribute the stricter side's deciding rule for the label.
        if effect == parent.effect:
            return Decision(effect, parent.rule, parent.default_reason)
        return Decision(effect, child.rule, child.default_reason)

    # -- public entry -------------------------------------------------------

    async def run_turn(
        self,
        session: Session,
        user_text: str,
        *,
        emit: EmitFn,
        approve: ApproveFn,
    ) -> str:
        ws = Path(session.workspace_root).expanduser()
        self.workspace = (
            ws.resolve() if ws.is_absolute() else (Path.cwd() / ws).resolve()
        )
        session.profile = self.settings.active_profile or session.profile
        active = self.settings.active()
        if active is not None:
            session.model = active.model
        session.messages.append({"role": "user", "content": user_text})
        session.retitle_from_first_user()
        await asyncio.to_thread(self.store.save, session)
        profile, key, error_text = self._profile_and_key()
        if profile is None or key is None:
            await self._emit(emit, ErrorBlock(error_text or "! ERROR no provider"))
            await self._emit(emit, TurnFinished("error"))
            return "error"

        async def save_session() -> None:
            await asyncio.to_thread(self.store.save, session)

        outcome, _ = await self._run_conversation(
            session.messages,
            system_prompt=SYSTEM_PROMPT,
            profile=profile,
            api_key=key,
            emit=emit,
            approve=approve,
            max_iterations=self.settings.max_iterations,
            depth=0,
            child_rules=(),
            requested_by="parent session",
            save=save_session,
        )
        return outcome

    # -- core conversation loop ----------------------------------------------

    async def _save_quiet(self, save: Callable[[], Awaitable[None]] | None) -> None:
        if save is None:
            return
        try:
            await save()
        except asyncio.CancelledError:
            self._uncancel()
            await save()

    async def _run_conversation(
        self,
        messages: list[dict],
        *,
        system_prompt: str,
        profile: ProviderProfile,
        api_key: str,
        emit: EmitFn,
        approve: ApproveFn,
        max_iterations: int,
        depth: int,
        child_rules: tuple[Rule, ...],
        requested_by: str,
        save: Callable[[], Awaitable[None]] | None,
        definition: SubagentDef | None = None,
    ) -> tuple[str, str]:
        tools_map = self.available_tools(depth=depth, definition=definition)
        enabled = self.settings.enabled_tools

        for _iteration in range(max_iterations):
            wire = [{"role": "system", "content": system_prompt}] + to_wire(messages)
            limit = profile.context_limit or 128000
            if _estimate_tokens(wire) > limit:
                await self._emit(
                    emit,
                    ErrorBlock(
                        "! Context limit reached — this conversation exceeds "
                        "the configured context budget and no request was sent. "
                        "Start a new session (ctrl+s, then n) or remove messages."
                    ),
                )
                await self._emit(emit, TurnFinished("blocked"))
                return "blocked", ""

            schemas = tool_schemas(tools_map, enabled)
            text_parts: list[str] = []
            slots: dict[int, dict[str, Any]] = {}
            finish_reason = ""
            got_event = False
            attempts = 0
            total_attempts = max(1, profile.retries)
            failure: ProviderError | None = None
            try:
                while True:
                    attempts += 1
                    try:
                        await self._emit(emit, StatusChanged("streaming"))
                        async for event in stream_chat(
                            profile,
                            api_key,
                            wire,
                            schemas,
                            transport=self.transport,
                            debug=lambda line: self._log(redact(line, api_key)),
                        ):
                            got_event = True
                            if isinstance(event, TextDelta):
                                text_parts.append(event.text)
                                await self._emit(emit, StreamTextDelta(event.text))
                            elif isinstance(event, ToolCallDelta):
                                slot = slots.setdefault(
                                    event.index,
                                    {"id": "", "name": "", "args": ""},
                                )
                                if event.call_id:
                                    slot["id"] = event.call_id
                                if event.name and not slot["name"]:
                                    slot["name"] = event.name
                                    await self._emit(
                                        emit, StatusChanged(f"calling {event.name}…")
                                    )
                                slot["args"] += event.args_fragment
                            elif isinstance(event, StreamDone):
                                finish_reason = event.finish_reason
                        failure = None
                        break
                    except ProviderError as e:
                        failure = e
                        if e.retryable and attempts < total_attempts and not got_event:
                            await self._emit(
                                emit,
                                StatusChanged(
                                    "retrying",
                                    f"attempt {attempts + 1}/{total_attempts}",
                                ),
                            )
                            self._log(
                                f"retrying attempt {attempts + 1}/{total_attempts}: {e}"
                            )
                            await asyncio.sleep(min(0.5 * (2 ** (attempts - 1)), 8.0))
                            continue
                        break
            except asyncio.CancelledError:
                self._uncancel()
                partial = "".join(text_parts)
                if partial:
                    messages.append(
                        {"role": "assistant", "content": partial, "status": "aborted"}
                    )
                await self._save_quiet(save)
                await self._emit(emit, TurnFinished("aborted"))
                return "aborted", partial

            if failure is not None:
                partial = "".join(text_parts)
                if partial:
                    messages.append(
                        {"role": "assistant", "content": partial, "status": "error"}
                    )
                    await self._save_quiet(save)
                await self._emit(
                    emit, ErrorBlock(self._failure_text(failure, profile, attempts))
                )
                await self._emit(emit, TurnFinished("error"))
                return "error", partial

            calls = [
                {
                    "id": slots[i]["id"] or f"call_{i}",
                    "name": slots[i]["name"],
                    "arguments": slots[i]["args"],
                }
                for i in sorted(slots)
            ]
            content = "".join(text_parts)
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": content}
            if calls:
                assistant_msg["tool_calls"] = calls
            messages.append(assistant_msg)
            await self._save_quiet(save)
            if not calls:
                await self._emit(emit, TurnFinished("done"))
                return "done", content

            for idx, call in enumerate(calls):
                try:
                    result_msg, status = await self._execute_tool(
                        call,
                        tools_map=tools_map,
                        profile=profile,
                        api_key=api_key,
                        emit=emit,
                        approve=approve,
                        depth=depth,
                        child_rules=child_rules,
                        requested_by=requested_by,
                    )
                except asyncio.CancelledError:
                    self._uncancel()
                    result_msg = {
                        "role": "tool",
                        "tool_call_id": str(call.get("id", "")),
                        "name": str(call.get("name", "")),
                        "content": "interrupted",
                        "status": "interrupted",
                    }
                    status = "interrupted"
                    await self._emit(
                        emit,
                        ToolBlockFinished(
                            str(call.get("id", "")), "interrupted", "interrupted"
                        ),
                    )
                messages.append(result_msg)
                await self._save_quiet(save)
                if status == "interrupted":
                    # Remaining calls in this batch still need tool results,
                    # or the next wire request is malformed.
                    for remaining in calls[idx + 1 :]:
                        rname = str(remaining.get("name", ""))
                        rid = str(remaining.get("id", ""))
                        rsummary = tool_summary(rname, {})
                        await self._emit(emit, ToolBlockStarted(rid, rname, rsummary))
                        await self._emit(
                            emit,
                            ToolBlockFinished(rid, "interrupted", "interrupted"),
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": rid,
                                "name": rname,
                                "content": "interrupted",
                                "status": "interrupted",
                            }
                        )
                    await self._save_quiet(save)
                    await self._emit(emit, TurnFinished("aborted"))
                    return "aborted", content
            _ = finish_reason

        await self._emit(
            emit,
            Notice(
                f"! Stopped — max iterations reached ({max_iterations}). "
                "No further model calls were made."
            ),
        )
        await self._emit(emit, TurnFinished("max_iterations"))
        return "max_iterations", ""

    def _failure_text(
        self, e: ProviderError, profile: ProviderProfile, attempts: int
    ) -> str:
        if e.timed_out:
            return f"! ERROR request timed out after {profile.timeout:g}s."
        text = f"! ERROR {e.message}"
        if e.status == 401:
            text += f" — check {profile.api_key_env} in your environment."
        if e.retryable and attempts > 1:
            text += f" (after {attempts} attempts)"
        return text

    # -- single tool execution -----------------------------------------------

    async def _execute_tool(
        self,
        call: dict,
        *,
        tools_map: dict[str, Tool],
        profile: ProviderProfile,
        api_key: str,
        emit: EmitFn,
        approve: ApproveFn,
        depth: int,
        child_rules: tuple[Rule, ...],
        requested_by: str,
    ) -> tuple[dict, str]:
        call_id = str(call.get("id", ""))
        name = str(call.get("name", ""))
        raw_args = call.get("arguments", "") or "{}"
        summary = ""

        async def _finish(status: str, output: str) -> tuple[dict, str]:
            await self._emit(emit, ToolBlockFinished(call_id, status, output))
            return (
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": output,
                    "status": status,
                },
                status,
            )

        try:
            args = json.loads(raw_args)
            if not isinstance(args, dict):
                raise TypeError("arguments must be a JSON object")
        except (json.JSONDecodeError, TypeError) as e:
            summary = tool_summary(name, {})
            await self._emit(emit, ToolBlockStarted(call_id, name, summary))
            return await _finish("error", f"Error: invalid arguments for {name}: {e}.")

        tool = tools_map.get(name)
        if tool is None:
            known = ", ".join(sorted(tools_map)) or "none"
            summary = tool_summary(name, args)
            await self._emit(emit, ToolBlockStarted(call_id, name, summary))
            return await _finish(
                "error", f"Error: unknown tool '{name}'. Available tools: {known}."
            )

        # Required-argument validation (AC-19) before any execution.
        required = tool.parameters.get("required") or []
        missing = [k for k in required if k not in args]
        if missing:
            summary = tool_summary(name, args)
            await self._emit(emit, ToolBlockStarted(call_id, name, summary))
            return await _finish(
                "error",
                f"Error: invalid arguments for {name}: missing {', '.join(missing)}.",
            )

        summary = tool_summary(name, args)
        candidates = _resource_candidates(name, args, self.workspace)
        resource = candidates[0]
        decision = self._evaluate(
            name, candidates, depth=depth, child_rules=child_rules, tool_kind=tool.kind
        )

        allow_outside = (
            decision.from_rule
            and decision.effect == "allow"
            and _resolved_outside(name, args, self.workspace)
        )

        if decision.effect == "deny":
            await self._emit(emit, ToolBlockStarted(call_id, name, summary))
            return await _finish(
                "denied",
                f"Permission denied for {name}: {describe(decision)}. "
                "Do not retry the same action.",
            )

        if decision.effect == "ask":
            await self._emit(emit, StatusChanged("waiting approval", name))
            request = ApprovalRequest(
                tool_name=name,
                args=args,
                detail=_build_detail(
                    name, args, self.workspace, self.settings.tool_output_chars
                ),
                meta=f"{name} · requested by {requested_by} · {describe(decision)}",
                requested_by=requested_by,
            )
            try:
                outcome = await approve(request)
            except asyncio.CancelledError:
                self._uncancel()
                await self._emit(emit, ToolBlockStarted(call_id, name, summary))
                return await _finish("interrupted", "interrupted")
            if outcome == "deny":
                await self._emit(emit, ToolBlockStarted(call_id, name, summary))
                return await _finish(
                    "denied",
                    "Denied by the user. Do not retry the same action; "
                    "consider an alternative approach.",
                )
            if outcome == "always":
                rule = Rule(
                    action=name,
                    resource=resource,
                    effect="allow",
                    source="remembered",
                    scope="project",
                )
                self.rules.append(rule)
                self.loaded.remembered_rules.append(rule)
                remembered = [r for r in self.rules if r.source == "remembered"]
                try:
                    save_remembered(self.loaded.permissions_path, remembered)
                except OSError as e:  # persistence must not kill the turn
                    self._log(f"could not persist remembered rule: {e}")
                allow_outside = True
            else:  # approve once: explicit approval for this exact action
                allow_outside = True

        await self._emit(emit, ToolBlockStarted(call_id, name, summary))
        await self._emit(emit, StatusChanged("running tool", name))
        self._log(f"tool→ {name} {summary}")
        if name == "delegate":
            output, status = await self._run_delegate(
                args, profile=profile, api_key=api_key, emit=emit, approve=approve
            )
            self._log(
                f"tool← {name} status={status} chars={len(output)} "
                f"{' '.join(output.split())[:300]}"
            )
            return await _finish(status, output)

        ctx = ToolContext(
            workspace_root=self.workspace,
            output_chars=self.settings.tool_output_chars,
            allow_outside=allow_outside,
        )
        pending: set[asyncio.Task] = set()

        def _chunk(text: str) -> None:
            task = asyncio.ensure_future(
                self._emit(emit, ToolOutputDelta(call_id, text))
            )
            pending.add(task)
            task.add_done_callback(pending.discard)

        try:
            if inspect.iscoroutinefunction(tool.handler):
                output = await cast(Awaitable[str], tool.handler(ctx, args, _chunk))
            else:
                output = await asyncio.to_thread(
                    cast(Callable[..., str], tool.handler), ctx, args, None
                )
            status = "done"
        except ToolError as e:
            output, status = str(e), "error"
        except asyncio.CancelledError:
            self._uncancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            self._log(f"tool← {name} status=interrupted")
            return await _finish("interrupted", "interrupted")
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._log(
            f"tool← {name} status={status} chars={len(output)} "
            f"{' '.join(output.split())[:300]}"
        )
        return await _finish(status, output)

    # -- subagent delegation ---------------------------------------------------

    async def _run_delegate(
        self,
        args: dict,
        *,
        profile: ProviderProfile,
        api_key: str,
        emit: EmitFn,
        approve: ApproveFn,
    ) -> tuple[str, str]:
        agent_name = args.get("agent")
        task = args.get("task")
        if not isinstance(agent_name, str) or not agent_name:
            return "Error: delegate requires an 'agent' name.", "error"
        if not isinstance(task, str) or not task.strip():
            return "Error: delegate requires a non-empty 'task'.", "error"
        definition = self.definitions.get(agent_name)
        if definition is None:
            known = ", ".join(sorted(self.definitions)) or "none"
            return (
                f"Error: unknown subagent '{agent_name}'. Available: {known}.",
                "error",
            )
        child_profile = profile
        child_key = api_key
        if definition.model:
            child_profile = dataclasses.replace(profile, model=definition.model)
        async with self._semaphore:
            child_messages: list[dict] = [{"role": "user", "content": task}]

            async def _suppress(
                event: Any,
            ) -> None:  # child events stay out of the parent transcript
                return None

            async def _approve_child(request: ApprovalRequest) -> str:
                relabeled = dataclasses.replace(
                    request, requested_by=f"subagent {definition.name}"
                )
                return await approve(relabeled)

            outcome, text = await self._run_conversation(
                child_messages,
                system_prompt=definition.system_prompt,
                profile=child_profile,
                api_key=child_key,
                emit=_suppress,
                approve=_approve_child,
                max_iterations=self.settings.subagent_max_iterations,
                depth=1,
                child_rules=definition.rules,
                requested_by=f"subagent {definition.name}",
                save=None,
                definition=definition,
            )
        if outcome == "done":
            rendered = text.strip() or "(subagent returned no text)"
            return (
                truncate_output(rendered, self.settings.tool_output_chars),
                "done",
            )
        if outcome == "aborted":
            return "interrupted", "interrupted"
        return f"Subagent ended with status {outcome}: {text[:500]}", "error"

    def reload_definitions(self) -> tuple[dict[str, SubagentDef], list[str]]:
        from hernnessy.subagents import load_definitions

        self.definitions, errors = load_definitions(self.loaded.agents_dir)
        return self.definitions, errors

    def rebuild_rules(self) -> None:
        self.rules = list(self.loaded.effective_rules)
