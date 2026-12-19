"""What the agent can do: make_mcp(task) -> a BrownoutMCP tool server for ONE episode.

Rules:
- make_mcp(None) must work: Brownout lists the tools before any episode starts (tool bodies don't run then).
- Return ToolResult(text, structured): the model reads `text`; `structured` (structuredContent) goes into the
  trace for the verifier, e.g. evidence_ids = which pieces of evidence the agent actually retrieved.
- Never put task.spec["gold"] in a tool result: the tools are the only window the model has.
- Mark the tool that ends the episode with is_terminal=True; put what it submits in structured["submission"].

Run these tools as a server on their own (for Claude Code, curl, MCP Inspector):
    python -m src.mcp_core --folder experiments/example_lookup --task-id acme-revenue --http 8770
"""

from src.mcp_core import BrownoutMCP, ToolResult


def make_mcp(task):
    mcp = BrownoutMCP("example-lookup", version="0.1.0")
    docs = task.spec["docs"] if task is not None else {}

    @mcp.tool(description="List the ids of the documents you can read.")
    def list_docs():
        return ToolResult("\n".join(sorted(docs)), {"doc_ids": sorted(docs)})

    @mcp.tool(description="Read the financial table of one document, by its id from list_docs.")
    def get_table(doc_id: str):
        if doc_id not in docs:
            return ToolResult(f"no document {doc_id!r}; call list_docs", is_error=True)
        return ToolResult(docs[doc_id], {"doc_id": doc_id, "evidence_ids": [f"{doc_id}:table"]})

    @mcp.tool(description="Submit your final answer (just the number). Ends the episode.",
              is_terminal=True, read_only=False)
    def submit_answer(answer: str):
        return ToolResult("answer received", {"submission": {"answer": answer.strip()}})

    return mcp

