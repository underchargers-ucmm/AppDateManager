#!/usr/bin/env python3
"""Which program is behind an ADM connection, as macOS sees it. The name a client gives for itself proves nothing.

Run it directly to list every ADM connection on this Mac, with the reason for each answer. It only reads.
"""
import ctypes
import os
import subprocess
import sys

ANTHROPIC = 'anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW"'
CLAUDE = 'identifier "com.anthropic.claudefordesktop" and ' + ANTHROPIC
SERVER = "/worker/mcp_server.py"
TUNNEL = "tunnel-client"


def processes():
    if sys.platform == "win32":
        import adm_windows
        return adm_windows.processes()
    listed = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=10)
    rows = (line.split(None, 2) for line in listed.stdout.splitlines())
    return {int(row[0]): (int(row[1]), row[2]) for row in rows if len(row) == 3}


def signed(pid, requirement):
    """0 when the running program meets the requirement, otherwise macOS's error number. The program itself is checked, not its name."""
    if sys.platform != "darwin":
        return -1
    base = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    pointer = ctypes.c_void_p
    for call, result, arguments in (
            (base.CFNumberCreate, pointer, [pointer, ctypes.c_long, pointer]),
            (base.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]),
            (base.CFDictionaryCreate, pointer, [pointer, pointer, pointer, ctypes.c_long, pointer, pointer]),
            (base.CFRelease, None, [pointer]),
            (security.SecCodeCopyGuestWithAttributes, ctypes.c_int32, [pointer, pointer, ctypes.c_uint32, pointer]),
            (security.SecRequirementCreateWithString, ctypes.c_int32, [pointer, ctypes.c_uint32, pointer]),
            (security.SecCodeCheckValidity, ctypes.c_int32, [pointer, ctypes.c_uint32, pointer])):
        call.restype, call.argtypes = result, arguments
    made = []
    try:
        made.append(base.CFNumberCreate(None, 3, ctypes.byref(ctypes.c_int32(pid))))  # 3: a 32-bit number.
        keys, values = (pointer * 1)(pointer.in_dll(security, "kSecGuestAttributePid").value), (pointer * 1)(made[0])
        made.append(base.CFDictionaryCreate(None, keys, values, 1, ctypes.addressof(ctypes.c_char.in_dll(base, "kCFTypeDictionaryKeyCallBacks")),
                                            ctypes.addressof(ctypes.c_char.in_dll(base, "kCFTypeDictionaryValueCallBacks"))))
        made.append(base.CFStringCreateWithCString(None, requirement.encode(), 0x08000100))  # UTF-8.
        code, rule = pointer(), pointer()
        status = security.SecRequirementCreateWithString(made[2], 0, ctypes.byref(rule))
        made.append(rule.value)
        if not status:
            status = security.SecCodeCopyGuestWithAttributes(None, made[1], 0, ctypes.byref(code))
            made.append(code.value)
        return status or security.SecCodeCheckValidity(code, 0, rule)
    finally:
        for item in made:
            if item:
                base.CFRelease(item)


def program(command):
    return os.path.basename((command.split() or [""])[0])


def parents(pid, table):
    found = []
    while pid in table and (pid := table[pid][0]) in table and pid > 1 and pid not in found:
        found.append(pid)
    return found


def tunnel_running():
    """Not knowing counts as running."""
    try:
        table = processes()
    except (OSError, ValueError, subprocess.SubprocessError):
        return True
    return not table or any(program(command) == TUNNEL for _, command in table.values())


def identify(pid=None):
    """"claude", "tunnel" (ChatGPT connects through it) or "unknown". Anything unclear is unknown, which gets the fewest rights.

    Claude means that every program between the connection and macOS itself is signed by Anthropic, and the first one is the Claude app.
    A terminal, a script or another app anywhere in between breaks that.
    """
    table = processes()
    chain = parents(pid or os.getpid(), table)
    if any(program(table[p][1]) == TUNNEL for p in chain):
        return "tunnel"
    if not chain or table[chain[-1]][0] != 1 or signed(chain[-1], CLAUDE) or any(signed(p, ANTHROPIC) for p in chain[:-1]):
        return "unknown"
    # A process number can be reused. The same chain afterwards means the programs checked are the ones that started this.
    again = processes()
    return "claude" if [again.get(p) for p in chain] == [table[p] for p in chain] else "unknown"


def main():
    table = processes()
    servers = [pid for pid, (_, command) in table.items() if SERVER in command and program(command).lower().startswith("python")]
    for pid in servers:
        print(f"{identify(pid)}: connection {pid}")
        for parent in parents(pid, table):
            print(f"    started by {os.path.basename(table[parent][1].split(' -')[0])[:60]}, Claude app {signed(parent, CLAUDE)}, Anthropic {signed(parent, ANTHROPIC)}")
    print("RESULT", len(servers), "connections. 0 means the signature is right.")


if __name__ == "__main__":
    if sys.platform == "darwin" and os.path.realpath(sys.prefix) != os.path.realpath(os.path.expanduser("~/.adm-mcp")):
        sys.exit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    main()
