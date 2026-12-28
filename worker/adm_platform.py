"""Import this before anything else that a Mac has and Windows does not. On a Mac it does nothing."""
import socket
import sys

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import adm_windows


def local_socket():
    """A connection that only programs of this user can open."""
    return adm_windows.LocalSocket() if WINDOWS else socket.socket(socket.AF_UNIX)
