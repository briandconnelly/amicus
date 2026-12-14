# /// script
# dependencies = ["fastmcp"]
# ///
"""A one-tool MCP server for measuring a host's tool-call timeout (docs/host-tool-timeouts/).

`sleep(seconds, progress)` sleeps, optionally sending a progress notification every 5 s, and
appends `start`, `end ok` or `aborted` lines to the log file named by argv[1], so the log
shows whether the host held the call or cancelled it, and after how long.

    uv run --script scripts/probe_host_tool_timeout.py /path/to/probe.log
"""

import asyncio
import sys
import time
from pathlib import Path

from fastmcp import Context, FastMCP

LOG = Path(sys.argv[1])
app = FastMCP("probe")


def log(message: str) -> None:
    with LOG.open("a") as f:
        f.write(f"{time.time():.1f} {message}\n")


@app.tool
async def sleep(seconds: int, progress: bool, ctx: Context) -> str:
    """Sleep for `seconds`, optionally sending a progress notification every 5 s."""
    meta = getattr(ctx.request_context, "meta", None)
    token = meta.get("progressToken") if isinstance(meta, dict) else None
    log(f"start seconds={seconds} progress={progress} progress_token={token!r}")
    began = time.monotonic()
    try:
        while time.monotonic() - began < seconds:
            await asyncio.sleep(5)
            if progress:
                await ctx.report_progress(time.monotonic() - began, seconds, "sleeping")
    except BaseException as exc:
        log(f"aborted {type(exc).__name__} after {time.monotonic() - began:.0f}s")
        raise
    log(f"end ok after {time.monotonic() - began:.0f}s")
    return f"slept {seconds}"


if __name__ == "__main__":
    app.run()
