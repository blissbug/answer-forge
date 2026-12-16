import pytest
from mcp import Client

from app.mcp_server import mcp


@pytest.mark.asyncio
async def test_document_tool_is_discoverable():
    async with Client(mcp) as client:
        tools = await client.list_tools()
    tool = next(item for item in tools.tools if item.name == "list_documents")
    assert "workspace_id" in tool.input_schema["properties"]
    assert {"list_workspaces", "list_documents", "get_document_status", "search_knowledge", "ask_knowledge", "upload_document"} <= {item.name for item in tools.tools}
