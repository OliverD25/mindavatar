import inspect
import re
import types
from datetime import date
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import typer
from pydantic import BaseModel
from pydantic.fields import FieldInfo

_SCALARS = (str, int, float)
_DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def signature_params(model: type[BaseModel]) -> list[inspect.Parameter]:
    return [_param(name, info, model) for name, info in model.model_fields.items()]


def _param(name: str, info: FieldInfo, model: type[BaseModel]) -> inspect.Parameter:
    flag = "--" + name.replace("_", "-")
    kind = _unwrap_optional(info.annotation)
    help_text = info.description
    if kind is bool:
        option = typer.Option(f"{flag}/--no-{flag[2:]}", help=help_text)
        return _keyword(name, bool | None, option, None)
    if get_origin(kind) is Literal or kind is date:
        # The door takes text and checks it in refusal(); typer cannot parse these types.
        metavar = "|".join(map(str, get_args(kind))) if kind is not date else "YYYY-MM-DD"
        option = typer.Option(flag, help=help_text, metavar=metavar)
        if info.is_required():
            return _keyword(name, str, option, inspect.Parameter.empty)
        return _keyword(name, str | None, option, None)
    if kind in _SCALARS or (get_origin(kind) is list and get_args(kind) == (str,)):
        option = typer.Option(flag, help=help_text)
        if info.is_required():
            return _keyword(name, kind, option, inspect.Parameter.empty)
        return _keyword(name, kind | None, option, None)
    raise TypeError(
        f"{model.__name__}.{name}: type {info.annotation!r} is not supported by the CLI door"
    )


def _keyword(name: str, annotation: Any, option: Any, default: Any) -> inspect.Parameter:
    return inspect.Parameter(
        name,
        inspect.Parameter.KEYWORD_ONLY,
        annotation=Annotated[annotation, option],
        default=default,
    )


def _unwrap_optional(annotation: Any) -> Any:
    if get_origin(annotation) in (Union, types.UnionType):
        rest = [a for a in get_args(annotation) if a is not type(None)]
        if len(rest) == 1:
            return rest[0]
    return annotation


def collect_params(model: type[BaseModel], kwargs: dict[str, Any]) -> dict[str, Any]:
    return {name: kwargs[name] for name in model.model_fields if kwargs.get(name) is not None}


def refusal(model: type[BaseModel], params: dict[str, Any]) -> str | None:
    for name, value in params.items():
        kind = _unwrap_optional(model.model_fields[name].annotation)
        if get_origin(kind) is Literal and value not in get_args(kind):
            choices = ", ".join(map(str, get_args(kind)))
            return f"--{name.replace('_', '-')}: '{value}' is not one of: {choices}"
        if kind is date and not _is_date(value):
            return f"--{name.replace('_', '-')}: '{value}' is not a date; write YYYY-MM-DD"
    return None


def _is_date(value: Any) -> bool:
    if not isinstance(value, str) or not _DATE_TEXT.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
