"""Keep an MCP connection through an update of ADM.

The client started this process, and ADM decides who the client is by looking at the programs above it. So nothing may stand in between:
the process replaces itself with the installed version, keeps its number, its parent and its pipes, and repeats the client's greeting to itself.
Every permission is looked up again by the new version.
"""
import json
import os
import pathlib
import sys
import tempfile
import threading

from anyio import to_thread

import adm_platform

MARK = "ADM_RESUME"  # The number of an open file without a name. Only this process has it.


class Pipe:
    """stdin and stdout for stdio_server(). It reads by itself, because a line read ahead would be lost at the change."""
    def __init__(self, changed, source=0, target=1):
        self.changed, self.source, self.target = changed, source, target
        self.rest, self.greeting, self.open, self.silent, self.again = b"", [], set(), None, False

    def resume(self):
        number = os.environ.pop(MARK, None)
        if number is None:
            return
        with os.fdopen(int(number), "rb") as saved:
            state = json.load(saved)
        # Lines are kept as text of one byte per character, so nothing in them changes.
        self.rest = "".join([*state["greeting"], state["rest"]]).encode("latin-1")
        self.silent, self.again = json.loads(state["greeting"][0].encode("latin-1"))["id"], True
        reap(os.getpid())

    def hand_over(self, line):
        saved = tempfile.TemporaryFile()
        saved.write(json.dumps({"greeting": [part.decode("latin-1") for part in self.greeting], "rest": (line + self.rest).decode("latin-1")}).encode())
        saved.seek(0)
        os.set_inheritable(saved.fileno(), True)
        try:
            os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], {**os.environ, MARK: str(saved.fileno())})
        except OSError:
            saved.close()  # This version goes on, and its own check refuses the call.

    def __aiter__(self):
        return self

    async def __anext__(self):
        while b"\n" not in self.rest:
            data = await to_thread.run_sync(os.read, self.source, 65536)
            if not data:
                raise StopAsyncIteration
            self.rest += data
        line, self.rest = self.rest.split(b"\n", 1)
        line += b"\n"
        try:
            message = json.loads(line)
        except ValueError:
            message = None
        method, ident = (message.get("method"), message.get("id")) if isinstance(message, dict) else (None, None)
        if method in ("initialize", "notifications/initialized"):
            self.greeting = [line] if method == "initialize" else [*self.greeting[:1], line]  # A tunnel greets again for each new session.
        elif method and ident is not None and len(self.greeting) == 2 and not self.open and self.changed():
            self.hand_over(line)  # Only between two calls, so no work is cut off.
        if method and ident is not None:
            self.open.add(ident)
        return line.decode("utf-8", "replace")

    async def write(self, text):
        message = json.loads(text)
        ident = message.get("id") if "method" not in message else None
        if ident is not None and ident == self.silent:
            self.silent = None  # The client had this answer from the version before.
        else:
            await to_thread.run_sync(self._write, text.encode())
        self.open.discard(ident)
        if self.again and self.silent is None:
            self.again = False
            await to_thread.run_sync(self._write, b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n')

    def _write(self, data):
        while data:
            data = data[os.write(self.target, data):]

    async def flush(self):
        pass


def reap(parent):
    """Programs that the version before started are still children of this process. Without this they would look alive after they end."""
    import adm_caller
    for pid, (above, _) in adm_caller.processes().items():
        if above == parent:
            threading.Thread(target=wait, args=(pid,), daemon=True).start()


def wait(pid):
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


def replaced(version, script):
    """changed() for an installed ADM: another complete version is in place. From source there is no version, and nothing changes."""
    from adm_worker import bundle_version

    def changed():
        if adm_platform.WINDOWS:  # No program can replace itself there. The old version refuses the call and asks for a new connection.
            return False
        try:
            now = bundle_version()
        except (OSError, ValueError):  # Being replaced right now.
            return False
        # An ADM from before this file could not repeat the greeting, for example after going back to it.
        return bool(version and now and now != version and pathlib.Path(script).is_file() and pathlib.Path(__file__).is_file())
    return changed


async def serve(mcp, version, script):
    from mcp.server.lowlevel import NotificationOptions
    from mcp.server.stdio import stdio_server
    pipe = Pipe(replaced(version, script), adm_platform.adm_windows.own_input() if adm_platform.WINDOWS else 0)
    pipe.resume()
    async with stdio_server(pipe, pipe) as (receive, send):
        server = mcp._mcp_server  # FastMCP's own run_stdio_async() does the same, without a choice of the pipes.
        await server.run(receive, send, server.create_initialization_options(NotificationOptions(tools_changed=True)))
