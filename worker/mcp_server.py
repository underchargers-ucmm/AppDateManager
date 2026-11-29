#!/usr/bin/env python3
"""Read-only MCP status via stdio; install mcp in an isolated environment."""
import pathlib,sqlite3
from mcp.server.fastmcp import FastMCP
mcp=FastMCP("AppDateManager")
DB=pathlib.Path.home()/"Library/Application Support/com.underchargers.appdatemanager/jobs.sqlite"
@mcp.tool()
def list_builds(limit:int=20)->list[dict]:
    """Return local build receipts, no execution or credentials."""
    if not DB.exists(): return []
    with sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True) as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute("SELECT id,project,sha,kind,state,detail FROM jobs ORDER BY id DESC LIMIT ?",(max(1,min(limit,100)),))]
if __name__=="__main__": mcp.run()
