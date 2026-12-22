import unittest

from src.ghostty import (
    AppleScriptCommandRunner,
    GhosttyKeySequence,
    build_key_sequence,
    escape_applescript_string,
    find_herdr_client_tty,
    generate_ghostty_applescript,
    parse_prefix,
)


class TestGhostty(unittest.TestCase):
    def test_find_herdr_client_tty(self):
        # Sample ps output with client, server, bridge, and unrelated processes
        ps_output = """
ttys001 bash
? /Users/user/.local/bin/herdr server
ttys002 herdr server --daemon
ttys003 /usr/local/bin/herdr remote-bridge --host example.com
ttys000 herdr
ttys004 herdr tab focus 2
"""
        tty = find_herdr_client_tty(ps_output)
        self.assertEqual(tty, "ttys000")

    def test_find_herdr_client_tty_full_path(self):
        ps_output = """
ttys005 /Users/user/.local/bin/herdr
? herdr server
"""
        tty = find_herdr_client_tty(ps_output)
        self.assertEqual(tty, "ttys005")

    def test_find_herdr_client_tty_not_found(self):
        ps_output = """
ttys001 bash
ttys002 herdr server
"""
        tty = find_herdr_client_tty(ps_output)
        self.assertIsNone(tty)

    def test_parse_prefix(self):
        key, mods = parse_prefix("ctrl+b")
        self.assertEqual(key, "b")
        self.assertEqual(mods, "control")

        key2, mods2 = parse_prefix("ctrl+a")
        self.assertEqual(key2, "a")
        self.assertEqual(mods2, "control")

        key3, mods3 = parse_prefix("b")
        self.assertEqual(key3, "b")
        self.assertIsNone(mods3)

    def test_exact_key_sequence_structure(self):
        """Asserts exact sequence: PREFIX, 'g', delay, 'home', 'down' x N, 'enter'."""
        # Case N = 0 (Local target)
        seq_0 = build_key_sequence(prefix="ctrl+b", down_count=0, delay_seconds=0.05)
        # Expected steps:
        # 1. key 'b' with modifier 'control'
        # 2. key 'g'
        # 3. delay 0.05
        # 4. key 'home'
        # 5. (0 downs)
        # 6. key 'enter'
        self.assertEqual(seq_0[0], ("send_key", "b", "control"))
        self.assertEqual(seq_0[1], ("send_key", "g", None))
        self.assertEqual(seq_0[2], ("delay", 0.05))
        self.assertEqual(seq_0[3], ("send_key", "home", None))
        self.assertEqual(seq_0[4], ("send_key", "enter", None))
        self.assertEqual(len(seq_0), 5)

        # Case N = 3 (Remote target requiring 3 downs)
        seq_3 = build_key_sequence(prefix="ctrl+b", down_count=3, delay_seconds=0.05)
        self.assertEqual(seq_3[0], ("send_key", "b", "control"))
        self.assertEqual(seq_3[1], ("send_key", "g", None))
        self.assertEqual(seq_3[2], ("delay", 0.05))
        self.assertEqual(seq_3[3], ("send_key", "home", None))
        self.assertEqual(seq_3[4], ("send_key", "arrowDown", None))
        self.assertEqual(seq_3[5], ("send_key", "arrowDown", None))
        self.assertEqual(seq_3[6], ("send_key", "arrowDown", None))
        self.assertEqual(seq_3[7], ("send_key", "enter", None))
        self.assertEqual(len(seq_3), 8)

    def test_applescript_generation_adheres_to_ghostty_sdef(self):
        script = generate_ghostty_applescript(
            target_tty="ttys000",
            prefix="ctrl+b",
            down_count=2,
            delay_seconds=0.05,
            focus=True,
        )

        # Must use Ghostty application dictionary
        self.assertIn('tell application "Ghostty"', script)
        self.assertIn("terminals", script)
        self.assertIn("tty of", script)

        # Must use Ghostty 'send key' and 'focus' verbs per the Ghostty AppleScript dictionary
        self.assertIn('send key "b" modifiers "control" to targetTerminal', script)
        self.assertIn('send key "g" to targetTerminal', script)
        self.assertIn("delay 0.05", script)
        self.assertIn('send key "home" to targetTerminal', script)
        self.assertIn('send key "arrowDown" to targetTerminal', script)
        self.assertIn('send key "enter" to targetTerminal', script)
        self.assertIn("focus targetTerminal", script)

        # Absolutely NO System Events or System Events keystrokes
        self.assertNotIn("System Events", script)
        self.assertNotIn("keystroke", script)
        self.assertNotIn("key code", script)

    def test_applescript_generation_focus_only_no_keys(self):
        """When machine switching is not needed (e.g. 0 enabled remotes), only focus."""
        script = generate_ghostty_applescript(
            target_tty="ttys000",
            prefix="ctrl+b",
            down_count=None,  # No keys sent
            focus=True,
        )
        self.assertIn('tell application "Ghostty"', script)
        self.assertIn("focus targetTerminal", script)
        self.assertNotIn("send key", script)

    def test_applescript_escaping(self):
        unsafe = 'hello "world" \\ backslash'
        escaped = escape_applescript_string(unsafe)
        self.assertEqual(escaped, 'hello \\"world\\" \\\\ backslash')

    def test_no_query_text_sent_to_navigator(self):
        """Ensure script never contains arbitrary query text."""
        script = generate_ghostty_applescript(
            target_tty="ttys000",
            prefix="ctrl+b",
            down_count=1,
            delay_seconds=0.05,
            focus=True,
        )
        # Should not contain input text or any user search strings
        self.assertNotIn("input text", script)


if __name__ == "__main__":
    unittest.main()
