from __future__ import annotations

import datetime
import decimal
import json
from collections import OrderedDict
from typing import Any

from pydantic import ValidationError

import frappe_mcp.server.tools as tools
from frappe_mcp.server import types


def handle_call_tool(params, tool_registry: OrderedDict[str, tools.Tool]):
    """
    Handles the tools/call request from the client.
    """
    call_params = types.CallToolRequestParams.model_validate(params)
    tool_name = call_params.name
    arguments = call_params.arguments or {}

    if tool_name not in tool_registry:
        # TODO: Figure out how to return a proper JSON-RPC error
        # For now, return a result with an error indication.
        error_content = types.TextContent(text=f"Tool '{tool_name}' not found.")
        result = types.CallToolResult(content=[error_content], isError=True)
        return result.model_dump(exclude_none=True, by_alias=True)

    tool_info = tool_registry[tool_name]
    fn = tool_info.get('fn')

    if not fn:
        error_content = types.TextContent(
            text=f"Tool '{tool_name}' has no associated function."
        )
        result = types.CallToolResult(content=[error_content], isError=True)
        return result.model_dump(exclude_none=True, by_alias=True)

    try:
        tool_result = fn(**arguments)
    except Exception as e:
        return _get_error_result(tool_name, arguments, e, tool_info, tool_body_completed=False)

    try:
        return _get_result(tool_result)
    except Exception as e:
        return _get_error_result(tool_name, arguments, e, tool_info, tool_body_completed=True)


def _get_result(tool_result):
    # TODO: check if tool_result is list of content blocks, if so, return it as is

    json_safe_result = _json_safe(tool_result)
    content = types.TextContent(text='')
    if isinstance(json_safe_result, str):
        content.text = json_safe_result

    structured = None
    content.text = content.text or json.dumps(json_safe_result)
    if isinstance(json_safe_result, dict):
        structured = json_safe_result

    result = types.CallToolResult(
        content=[content], structuredContent=structured, isError=False
    )

    return result.model_dump(exclude_none=True, by_alias=True)


def _get_error_result(
    tool_name: str,
    arguments: dict[str, Any],
    exc: Exception,
    tool_info: tools.Tool,
    *,
    tool_body_completed: bool,
):
    write_may_have_committed = _tool_may_write(tool_info)
    error = {
        "tool": tool_name,
        "target": _get_error_target(arguments),
        "exception_class": exc.__class__.__name__,
        "message": str(exc),
        "write_may_have_committed": write_may_have_committed,
        "tool_body_completed": tool_body_completed,
        "result_serialization_failed": tool_body_completed,
    }
    error_content = types.TextContent(text=f"Error calling tool '{tool_name}': {exc}")
    result = types.CallToolResult(
        content=[error_content],
        structuredContent={"error": error},
        isError=True,
    )
    return result.model_dump(exclude_none=True, by_alias=True)


def _tool_may_write(tool_info: tools.Tool) -> bool:
    annotations = tool_info.get('annotations') or {}
    return not annotations.get('readOnlyHint', False)


def _get_error_target(arguments: dict[str, Any]) -> dict[str, Any]:
    doc = arguments.get('doc')
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except Exception:
            doc = None

    if isinstance(doc, dict):
        return {
            "doctype": doc.get("doctype"),
            "name": doc.get("name") or doc.get("docname"),
        }

    return {
        "doctype": arguments.get("doctype"),
        "name": arguments.get("name") or arguments.get("docname") or arguments.get("old_name"),
    }


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=_json_default))


def _json_default(value: Any) -> Any:
    try:
        from frappe.utils.response import json_handler

        return json_handler(value)
    except Exception:
        pass

    if isinstance(value, datetime.date | datetime.datetime | datetime.time):
        return str(value)
    if isinstance(value, datetime.timedelta):
        return str(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if hasattr(value, 'as_dict'):
        return value.as_dict()
    if isinstance(value, Exception):
        return repr(value)
    return str(value)


def handle_list_tools(params, tool_registry: OrderedDict[str, tools.Tool]):
    """
    Handles the tools/list request from the client.
    https://modelcontextprotocol.io/specification/2025-06-18/tools/list#toolslist
    """
    # TODO: add pagination support
    types.ListToolsRequestParams.model_validate(params)

    tool_list = []
    for tool_info in tool_registry.values():
        if tool := get_validated_tool(tool_info):
            tool_list.append(tool)

    result = types.ListToolsResult(tools=tool_list, nextCursor=None)
    return result.model_dump(exclude_none=True, by_alias=True)


def get_validated_tool(tool: tools.Tool):
    t = {
        'name': tool.get('name'),
        'description': tool.get('description'),
        'inputSchema': tool.get('input_schema'),
        'outputSchema': tool.get('output_schema'),
        'annotations': tool.get('annotations'),
    }

    if t['outputSchema'] is None:
        del t['outputSchema']
    if t['annotations'] is None:
        del t['annotations']

    try:
        return types.Tool.model_validate(t)
    except ValidationError as e:
        print(e)
    return None


def safe_dumps(data: Any) -> str:
    try:
        return json.dumps(data)
    except Exception:
        return str(data)
