"""Synthetic tools that let the LLM discover and invoke MCP prompts."""

import json
import logging
from typing import Any, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools.structured import StructuredTool

from ols.utils.mcp_utils import (
    MCPServersDict,
    PromptInfo,
    gather_mcp_prompts,
    get_mcp_prompt,
)

logger = logging.getLogger(__name__)

_cached_prompts: list[PromptInfo] = []
_cached_servers_config: MCPServersDict = {}


def _set_context(
    servers_config: MCPServersDict, prompts: list[PromptInfo]
) -> None:
    """Store the MCP server config and discovered prompts for tool handlers."""
    global _cached_prompts, _cached_servers_config  # noqa: PLW0603
    _cached_servers_config = servers_config
    _cached_prompts = prompts


async def _list_mcp_prompts_handler() -> tuple[str, None]:
    """Return a JSON list of available MCP prompts with metadata."""
    if not _cached_prompts:
        return json.dumps(
            {"prompts": [], "message": "No MCP prompts are currently available."}
        ), None
    summary = []
    for p in _cached_prompts:
        summary.append(
            {
                "server": p["server"],
                "name": p["name"],
                "description": p["description"],
                "arguments": p["arguments"],
            }
        )
    return json.dumps({"prompts": summary}, indent=2), None


async def _use_mcp_prompt_handler(
    server: str,
    prompt_name: str,
    arguments: Optional[str] = None,
) -> tuple[str, None]:
    """Invoke an MCP prompt and return its messages as text.

    Args:
        server: Name of the MCP server that provides the prompt.
        prompt_name: Name of the prompt to invoke.
        arguments: Optional JSON string of key-value arguments for the prompt.

    Returns:
        Tuple of (prompt messages formatted as text, None artifact).
    """
    args_dict: dict[str, str] | None = None
    if arguments:
        if isinstance(arguments, dict):
            args_dict = arguments
        else:
            try:
                args_dict = json.loads(arguments)
            except (json.JSONDecodeError, TypeError):
                return f"Error: 'arguments' must be a JSON string or dict, got: {arguments}", None

    if not _cached_servers_config:
        return "Error: No MCP servers are configured.", None

    if server not in _cached_servers_config:
        available = list(_cached_servers_config.keys())
        return f"Error: Server '{server}' not found. Available servers: {available}", None

    try:
        messages: list[HumanMessage | AIMessage] = await get_mcp_prompt(
            _cached_servers_config, server, prompt_name, args_dict
        )
    except Exception as e:
        logger.error(
            "Failed to invoke prompt '%s' on server '%s': %s",
            prompt_name,
            server,
            e,
        )
        return f"Error invoking prompt '{prompt_name}': {e}", None

    parts: list[str] = []
    for msg in messages:
        role = "user" if isinstance(msg, HumanMessage) else "assistant"
        content = msg.content if isinstance(msg.content, str) else str(msg.content)
        parts.append(f"[{role}]\n{content}")
    return "\n\n---\n\n".join(parts), None


def build_prompt_tools(
    servers_config: MCPServersDict,
    prompts_list: list[PromptInfo],
) -> list[StructuredTool]:
    """Create the synthetic prompt tools and bind the runtime context.

    Args:
        servers_config: Active MCP server configurations.
        prompts_list: Previously gathered prompt metadata.

    Returns:
        List of StructuredTool instances for listing and using MCP prompts.
    """
    _set_context(servers_config, prompts_list)

    list_tool = StructuredTool.from_function(
        coroutine=_list_mcp_prompts_handler,
        name="_list_mcp_prompts",
        description=(
            "List all available MCP prompts from connected servers. "
            "Returns prompt names, descriptions, required arguments, "
            "and the server that provides each prompt. Use this to discover "
            "specialist diagnostic workflows before attempting manual investigation."
        ),
        args_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    )

    use_tool = StructuredTool.from_function(
        coroutine=_use_mcp_prompt_handler,
        name="_use_mcp_prompt",
        description=(
            "Invoke a specific MCP prompt to get a structured diagnostic or "
            "remediation workflow. The prompt returns expert-authored guidance "
            "with embedded cluster data. Supply the server name, prompt name, "
            "and any required arguments (as a JSON string)."
        ),
        args_schema={
            "type": "object",
            "properties": {
                "server": {
                    "type": "string",
                    "description": "Name of the MCP server providing the prompt.",
                },
                "prompt_name": {
                    "type": "string",
                    "description": "Name of the prompt to invoke.",
                },
                "arguments": {
                    "type": "string",
                    "description": (
                        "JSON string of key-value arguments for the prompt. "
                        "Example: '{\"policy_name\": \"my-policy\", \"cluster\": \"sno-abi\"}'"
                    ),
                },
            },
            "required": ["server", "prompt_name"],
        },
    )

    return [list_tool, use_tool]
