"""Run MCP tool functions locally so the owner context follows each graph task.

A shared stdio process has no request context. The model must never select
the notebook owner via tool arguments.
"""

from langchain_core.tools import BaseTool, tool

from backend.mcp.tools.calendar_tool import add_calendar_event, get_calendar_events
from backend.mcp.tools.notes_tool import (
    delete_note, get_notes, list_categories, move_note, save_note, search_notes_semantic, update_note,
)
from backend.mcp.tools.search_tool import web_search

_tools = {fn.__name__: tool(fn) for fn in (
    add_calendar_event, get_calendar_events, delete_note, get_notes, list_categories,
    move_note, save_note, search_notes_semantic, update_note, web_search,
)}


def get_tool(name: str) -> BaseTool | None:
    """Pobierz narzędzie MCP po nazwie."""
    return _tools.get(name)


def get_all_tools() -> list[BaseTool]:
    """Zwróć wszystkie załadowane narzędzia MCP."""
    return list(_tools.values())
