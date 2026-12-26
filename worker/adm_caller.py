#!/usr/bin/env python3
"""Which program is behind an ADM connection, as macOS sees it. The name a client gives for itself proves nothing.

Run it directly to list every ADM connection on this Mac. It only reads.
"""
import os
import subprocess

# The app itself. Claude's command-line tool is left out: a terminal that another AI controls could start it.
CLAUDE = '=anchor apple generic and identifier "com.anthropic.claudefordesktop" and certificate leaf[subject.OU] = "Q6L2SF6YDW"'
ADM = ("/worker/mcp_server.py", "/worker/adm_")


def processes():
    listed = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=10)
    rows = (line.split(None, 2) for line in listed.stdout.splitlines())
    return {int(row[0]): (int(row[1]), row[2]) for row in rows if len(row) == 3}


def is_claude(pid):
    """codesign checks the running program, not the file or the name."""
    try:
        return not subprocess.run(["/usr/bin/codesign", "--verify", "-R", CLAUDE, str(pid)], stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode
    except (OSError, subprocess.SubprocessError):
        return False


def program(command):
    return os.path.basename(command.split()[0])


def parents(pid, table):
    found = []
    while (pid := table.get(pid, (0, ""))[0]) > 1 and pid not in found:
        found.append(pid)
    return found


def identify(pid=None):
    """"claude", "tunnel" (ChatGPT connects through it) or "unknown". Anything unclear is unknown, which gets the fewest rights."""
    table = processes()
    chain = parents(pid or os.getpid(), table)
    if any(program(table[p][1]) == "tunnel-client" for p in chain):
        return "tunnel"
    if any(part in table[p][1] for p in chain for part in ADM):
        return "unknown"  # Started from one of ADM's own terminals.
    return "claude" if any(is_claude(p) for p in chain) else "unknown"


def main():
    table = processes()
    servers = [pid for pid, (_, command) in table.items() if ADM[0] in command and program(command).lower().startswith("python")]
    for pid in servers:
        chain = [os.path.basename(table[p][1].split(" -")[0])[:60] for p in parents(pid, table)]
        print(f"{identify(pid):8} connection {pid}, started by: {' < '.join(chain) or 'nothing that is still running'}")
    print("RESULT", len(servers), "connections")


if __name__ == "__main__":
    main()
