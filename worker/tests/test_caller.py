import os
import unittest
from unittest import mock

import adm_caller as who

SERVER = "/opt/python3 /Applications/AppDateManager.app/Contents/Resources/worker/mcp_server.py --permission-profile homebrew-arm"
CLAUDE = "/Applications/Claude.app/Contents/MacOS/Claude"
HELPER = "/Applications/Claude.app/Contents/Helpers/disclaimer /opt/python3"
TUNNEL = "/opt/homebrew/bin/tunnel-client run"


class Caller(unittest.TestCase):
    def ask(self, *chain, anthropic=(CLAUDE, HELPER), top=1, later=None):
        """chain runs from the connection up to the first program."""
        table = {n + 10: (n + 11, command) for n, command in enumerate(chain)}
        table[len(chain) + 9] = (top, chain[-1])

        def signed(pid, requirement):
            command = table[pid][1]
            return 0 if command in anthropic and (requirement == who.ANTHROPIC or command == CLAUDE) else -67050
        with mock.patch.object(who, "processes", side_effect=[table, later or table]), mock.patch.object(who, "signed", side_effect=signed):
            return who.identify(10)

    def test_claude_starts_the_connection_through_its_helper(self):
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE), "claude")

    def test_every_program_in_the_chain_must_be_signed(self):
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, anthropic=[CLAUDE]), "unknown")
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, anthropic=[HELPER]), "unknown")
        self.assertEqual(self.ask(SERVER, "/bin/zsh -lc x", HELPER, CLAUDE), "unknown")

    def test_the_first_program_must_be_the_claude_app(self):
        self.assertEqual(self.ask(SERVER, HELPER), "unknown")
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, "/bin/zsh -lc x"), "unknown")
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, top=999), "unknown")

    def test_the_tunnel_is_never_claude(self):
        self.assertEqual(self.ask(SERVER, TUNNEL), "tunnel")
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, TUNNEL), "tunnel")
        self.assertEqual(self.ask(SERVER, TUNNEL, HELPER, CLAUDE, anthropic=[TUNNEL, HELPER, CLAUDE]), "tunnel")

    def test_mentioning_the_tunnel_is_not_being_it(self):
        self.assertEqual(self.ask(SERVER, "/bin/zsh -c echo tunnel-client"), "unknown")

    def test_a_connection_without_a_parent_is_unknown(self):
        self.assertEqual(self.ask(SERVER), "unknown")

    def test_a_chain_that_changes_during_the_check_is_unknown(self):
        self.assertEqual(self.ask(SERVER, HELPER, CLAUDE, later={10: (1, SERVER)}), "unknown")

    def test_reads_the_process_table_of_this_computer(self):
        self.assertEqual(who.processes()[os.getpid()][0], os.getppid())
        self.assertNotEqual(who.identify(os.getpid()), "claude")


if __name__ == "__main__":
    unittest.main()
