import json
import logging
from typing import Any

import anyio
import mcp_types as types
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.stdio import stdio_server

import mindavatar
from mindavatar.core.commands import Command, Registry
from mindavatar.core.describe import default_registry
from mindavatar.core.execute import execute


def tool_schema(command: Command) -> dict[str, Any]:
    schema: dict[str, Any] = command.params.model_json_schema()
    if not command.changes_data:
        return schema
    properties: dict[str, Any] = schema.setdefault("properties", {})
    if "dry_run" in properties:
        raise ValueError(f"{command.name!r}: a params field named 'dry_run' clashes with the door")
    properties["dry_run"] = {
        "type": "boolean",
        "default": False,
        "description": "Show what would change; change nothing.",
    }
    return schema


def build_server(registry: Registry) -> Server[Any]:
    commands = {c.mcp_tool: c for c in registry.all()}
    tools = [
        types.Tool(name=name, description=c.summary, input_schema=tool_schema(c))
        for name, c in commands.items()
    ]

    async def list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        command = commands.get(params.name)
        if command is None:
            return types.CallToolResult(
                content=[types.TextContent(text=f"unknown tool {params.name!r}")], is_error=True
            )
        raw = dict(params.arguments or {})
        dry_run = bool(raw.pop("dry_run", False)) if command.changes_data else False
        result, _code = await anyio.to_thread.run_sync(
            lambda: execute(registry, command, raw, door="mcp", dry_run=dry_run)
        )
        payload = result.to_json_dict()
        return types.CallToolResult(
            content=[types.TextContent(text=json.dumps(payload, ensure_ascii=False, indent=2))],
            structured_content=payload,
            is_error=not result.ok,
        )

    return Server(
        "mindavatar",
        version=mindavatar.__version__,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def serve(registry: Registry) -> None:
    server = build_server(registry)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    anyio.run(serve, default_registry())


if __name__ == "__main__":
    main()
