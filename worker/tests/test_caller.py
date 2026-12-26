import unittest
from unittest import mock

import adm_caller as who

SERVER = "/opt/python3 /Applications/AppDateManager.app/Contents/Resources/worker/mcp_server.py --permission-profile homebrew-arm"
CLAUDE = "/Applications/Claude.app/Contents/MacOS/Claude"


class Caller(unittest.TestCase):
    def ask(self, *chain, signed=()):
        """chain runs from the server up to launchd."""
        table = {n + 10: (n + 11, command) for n, command in enumerate(chain)}
        table[len(chain) + 9] = (1, chain[-1])
        with mock.patch.object(who, "processes", return_value=table), mock.patch.object(who, "is_claude", side_effect=lambda pid: table[pid][1] in signed):
            return who.identify(10)

    def test_claude_is_the_signed_app_that_started_the_server(self):
        self.assertEqual(self.ask(SERVER, CLAUDE, signed=[CLAUDE]), "claude")

    def test_a_program_that_only_looks_like_claude_is_unknown(self):
        self.assertEqual(self.ask(SERVER, CLAUDE), "unknown")

    def test_the_tunnel_is_never_claude(self):
        self.assertEqual(self.ask(SERVER, "/opt/homebrew/bin/tunnel-client run"), "tunnel")
        self.assertEqual(self.ask(SERVER, CLAUDE, "/opt/homebrew/bin/tunnel-client run", signed=[CLAUDE]), "tunnel")

    def test_mentioning_the_tunnel_is_not_being_it(self):
        self.assertEqual(self.ask(SERVER, "/bin/zsh -c echo tunnel-client"), "unknown")

    def test_claude_started_from_an_adm_terminal_is_unknown(self):
        self.assertEqual(self.ask(SERVER, CLAUDE, "/bin/zsh -lc x", SERVER, signed=[CLAUDE]), "unknown")

    def test_a_server_without_a_parent_is_unknown(self):
        self.assertEqual(self.ask(SERVER), "unknown")

    def test_reads_the_process_table_of_this_computer(self):
        import os
        self.assertEqual(who.processes()[os.getpid()][0], os.getppid())
        self.assertEqual(who.identify(os.getpid()), "unknown")


if __name__ == "__main__":
    unittest.main()
