"""
Rejestr narzędzi MCP – singleton inicjalizowany przy starcie aplikacji.

LangGraph używa MultiServerMCPClient do uruchamiania serwera MCP
jako subprocess (transport stdio) i importowania narzędzi jako
LangChain tools.
"""

import os
import sys
from contextlib import AsyncExitStack
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

_mcp_client: MultiServerMCPClient | None = None
_exit_stack: AsyncExitStack | None = None
_tools: dict[str, BaseTool] = {}


def get_mcp_server_config() -> dict[str, Any]:
    return {
        "notebook": {
            "command": sys.executable,
            "args": ["-m", "backend.mcp.server"],
            "transport": "stdio",
            # Przekaż całe środowisko: bez tego podproces dostaje tylko HOME i PATH
            # (brak OPENAI_API_KEY i QDRANT_HOST z docker-compose → zapis do Qdrant
            # po cichu się nie udawał).
            "env": dict(os.environ),
        }
    }


async def init_mcp_tools() -> MultiServerMCPClient:
    """Uruchom klient MCP i załaduj narzędzia. Wywołaj przy starcie FastAPI."""
    global _mcp_client, _exit_stack, _tools

    _mcp_client = MultiServerMCPClient(get_mcp_server_config())

    # Stała sesja: bez niej każde wywołanie narzędzia uruchamia nowy
    # podproces serwera MCP (~2 s narzutu na każde wywołanie).
    _exit_stack = AsyncExitStack()
    try:
        session = await _exit_stack.enter_async_context(_mcp_client.session("notebook"))
        tools_list: list[BaseTool] = await load_mcp_tools(session, server_name="notebook")
    except BaseException:
        await _exit_stack.aclose()
        _exit_stack = None
        raise
    _tools = {tool.name: tool for tool in tools_list}

    return _mcp_client


async def close_mcp_client() -> None:
    """Zamknij sesję MCP (i podproces serwera) przy zatrzymaniu aplikacji."""
    global _mcp_client, _exit_stack, _tools
    if _exit_stack is not None:
        await _exit_stack.aclose()
    _exit_stack = None
    _mcp_client = None
    _tools = {}


def get_tool(name: str) -> BaseTool | None:
    """Pobierz narzędzie MCP po nazwie."""
    return _tools.get(name)


def get_all_tools() -> list[BaseTool]:
    """Zwróć wszystkie załadowane narzędzia MCP."""
    return list(_tools.values())
