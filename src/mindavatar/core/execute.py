from typing import Any

from pydantic import ValidationError

from mindavatar.core.audit import (
    AuditRecord,
    current_actor,
    format_time,
    mask_secrets,
    new_audit_id,
    now_utc,
    write_audit,
)
from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandFailed,
    CommandQueued,
    CommandRefused,
    Door,
    Registry,
)
from mindavatar.core.result import CommandResult, ErrorInfo, Verify
from mindavatar.core.settings import Settings, load_settings

EXIT_DONE = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
EXIT_QUEUED = 3


def execute(
    registry: Registry,
    command: Command,
    raw_params: dict[str, Any],
    *,
    door: Door,
    dry_run: bool = False,
    settings: Settings | None = None,
) -> tuple[CommandResult, int]:
    ctx = CommandContext(registry=registry, door=door, dry_run=dry_run and command.changes_data)
    result, code = _run(command, raw_params, ctx)
    if command.changes_data and not ctx.dry_run:
        result = _audit(command, raw_params, ctx, result, settings or load_settings())
    return result, code


def _run(
    command: Command, raw_params: dict[str, Any], ctx: CommandContext
) -> tuple[CommandResult, int]:
    base = {"action": command.action, "dry_run": ctx.dry_run}
    try:
        params = command.params.model_validate(raw_params)
        result = command.handler(params, ctx).model_copy(update=base)
        if result.ok and command.post_verify and command.changes_data and not ctx.dry_run:
            return _verified(command, params, ctx, result)
        return result, EXIT_DONE if result.ok else EXIT_FAILED
    except ValidationError as err:
        return _error(base, str(err)), EXIT_REFUSED
    except CommandQueued as err:
        return _error(base, str(err), err.hint, exception_id=err.exception_id), EXIT_QUEUED
    except CommandRefused as err:
        return _error(base, str(err), err.hint, data=err.data, verify=err.verify), EXIT_REFUSED
    except CommandFailed as err:
        return _error(base, str(err), err.hint, data=err.data, verify=err.verify), EXIT_FAILED
    except Exception as err:
        return _error(base, f"{type(err).__name__}: {err}"), EXIT_FAILED


def _verified(
    command: Command, params: Any, ctx: CommandContext, result: CommandResult
) -> tuple[CommandResult, int]:
    assert command.post_verify is not None
    try:
        verify = command.post_verify(params, ctx)
    except Exception as err:
        message = (
            f"The change WAS made, but the check after it crashed: {type(err).__name__}: {err}"
        )
        failed = result.model_copy(update={"ok": False, "error": ErrorInfo(message=message)})
        return failed, EXIT_FAILED
    if verify is None:
        return result, EXIT_DONE
    if verify.passed:
        return result.model_copy(update={"verify": verify}), EXIT_DONE
    message = (
        "The change WAS made, but the checks run after it did not pass. "
        "The result lists what changed."
    )
    hint = "Look at the changes, then fix the data or undo the change."
    failed = result.model_copy(
        update={"ok": False, "verify": verify, "error": ErrorInfo(message=message, hint=hint)}
    )
    return failed, EXIT_REFUSED


def _audit(
    command: Command,
    raw_params: dict[str, Any],
    ctx: CommandContext,
    result: CommandResult,
    settings: Settings,
) -> CommandResult:
    library_dir = result.audit_library or settings.library_dir
    if not library_dir.is_dir():
        return result
    now = now_utc()
    record = AuditRecord(
        audit_id=new_audit_id(now),
        time=format_time(now),
        actor=current_actor(),
        door=ctx.door,
        action=command.action,
        inputs=mask_secrets(raw_params),
        ok=result.ok,
        changes=[c.model_dump(mode="json", by_alias=True) for c in result.changes],
        verify=result.verify.model_dump() if result.verify else None,
        error=result.error.model_dump() if result.error else None,
    )
    try:
        audit_id = write_audit(library_dir, record)
    except OSError as err:
        warning = f"The audit line could not be written ({type(err).__name__}: {err})."
        return result.model_copy(update={"warnings": [*result.warnings, warning]})
    return result.model_copy(update={"audit_id": audit_id})


def _error(
    base: dict[str, Any],
    message: str,
    hint: str | None = None,
    exception_id: str | None = None,
    data: Any = None,
    verify: Verify | None = None,
) -> CommandResult:
    return CommandResult(
        ok=False,
        error=ErrorInfo(message=message, hint=hint),
        exception_id=exception_id,
        data=data,
        verify=verify,
        **base,
    )
