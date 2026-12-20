"""TODO: your tools. make_mcp(task) builds the tool server for one episode; make_mcp(None) must work.
Return ToolResult(text_for_the_model, structured_for_the_verifier). Never return task.spec["gold"].
"""

from src.mcp_core import BrownoutMCP, ToolResult


def make_mcp(task):
    mcp = BrownoutMCP("CHANGE-ME")

    @mcp.tool(description="Echo text back.")
    def echo(text: str):
        return ToolResult(text, {"evidence_ids": ["echo"]})

    @mcp.tool(description="Submit your final answer. Ends the episode.", is_terminal=True, read_only=False)
    def submit(answer: str):
        return ToolResult("received", {"submission": {"answer": answer}})

    return mcp
