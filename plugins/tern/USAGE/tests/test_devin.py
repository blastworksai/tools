"""Devin in USAGE: `devin auth status` identity, the `/usage` screen reader, and the wiring.

Synthetic fixtures only. The four screens in tests/fixtures/devin are captures of the Devin CLI's
terminal screens with the one local skill row replaced. No Devin process runs and no tmux starts
here: a scripted stand-in plays tmux, and the process boundary is faked.
"""
import ast
import json
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import patch

import metadata_providers as providers
import provider_metadata as helper
from usage_service import devin_screen, profiles, readers, spawn_roster
from usage_service.process_supervisor import Result, TIMEOUT, UNAVAILABLE

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "fixtures" / "devin"
TRUST, READY, MENU, PANEL = (
    (FIX / f"{name}.txt").read_text(encoding="utf-8")
    for name in ("trust-question", "ready", "slash-menu", "usage-panel"))
NOW = datetime(2026, 11, 24, 13, 34, 44, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)
EMAIL = "you@example.com"

AUTH_OK = f"""Logged in (via Devin).

Credentials:
  File:              /home/user/.local/share/devin/credentials.toml
  API server:        https://api.example.test

User:
  Name:              Example Person
  Email:             {EMAIL}
  User ID:           user-0123456789abcdef

Account:
  Tier:              Devin Pro
  Plan:              Pro
  Team ID:           team-1
  Enterprise:        no
  Telemetry:         enabled
"""
AUTH_OUT = ("Not logged in.\n  Credentials path: /home/user/.local/share/devin/credentials.toml\n"
            "Run `devin auth login` to authenticate.\n")  # what Devin prints, exit 0


def panel_with(daily="0% used · resets in 23h 25m", weekly="0% used · resets in 4d 23h"):
    out = []
    for line in PANEL.splitlines():
        if line.startswith(" Daily"):
            line = f" Daily   {'▖' * 20}  {daily}"
        elif line.startswith(" Weekly"):
            line = f" Weekly  {'▖' * 20}  {weekly}"
        out.append(line)
    return "\n".join(out)


def echo_with(mark):
    """No menu: a sent `/usage` above, drawn with the menu's mark, and `/usage` typed below it."""
    return PANEL.replace("❭ /usage", f"{mark} /usage").replace(
        "❭ Ask Devin to build features, fix bugs, or work on your code", "❭ /usage")


class FakeTmux:
    """Plays tmux for the driver: records every argv, answers captures from a script."""

    def __init__(self, captures, latency=0.0, honor=True):
        self.captures = list(captures)
        self.calls = []
        self.timing = []  # (subcommand, start, timeout)
        self.n = 0
        self.t = 0.0
        self.latency, self.honor = latency, honor

    def __call__(self, argv, *, cwd, timeout, cap, environ=None):
        self.calls.append(list(argv))
        sub = argv[5]
        self.timing.append((sub, self.t, timeout))
        if self.latency:
            if self.honor and self.latency > timeout:
                self.t += timeout
                return "timeout", b""
            self.t += self.latency
        if sub == "capture-pane":
            text = self.captures[min(self.n, len(self.captures) - 1)]
            self.n += 1
            return "ran", text.encode("utf-8")
        return "ran", b""

    def sleep(self, seconds):
        self.t += seconds

    def clock(self):
        return self.t

    def keys(self):
        return [("literal", c[-1]) if "-l" in c else ("key", c[-1]) for c in self.calls if c[5] == "send-keys"]

    def subs(self):
        return [c[5] for c in self.calls]


def trust_file(home, doc):
    path = Path(home) / devin_screen.TRUST_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    return path


class ScreenParserTests(unittest.TestCase):
    def test_the_captured_screens_are_what_the_proofs_expect(self):
        self.assertTrue(devin_screen.is_trust(TRUST) and not devin_screen.is_ready(TRUST))
        self.assertTrue(devin_screen.is_ready(READY) and not devin_screen.is_trust(READY))
        self.assertTrue(devin_screen.menu_ok(MENU) and not devin_screen.is_panel(MENU))
        self.assertTrue(devin_screen.is_panel(PANEL))
        self.assertFalse(devin_screen.menu_ok(READY) or devin_screen.is_panel(READY))

    def test_ready_needs_every_part_of_the_proof(self):
        for mutated in (READY.replace("Devin CLI", "Other CLI"), READY.replace("● ~/", "● /home/user"),
                        READY.replace("❭ Ask Devin", "> Ask Devin"),
                        READY + "\n Do you trust the authors of this directory?"):
            self.assertFalse(devin_screen.is_ready(mutated))

    def test_the_check_before_enter_accepts_either_mark_and_refuses_every_other_shape(self):
        for mark in ("│", "┃"):  # drawn by Devin CLI 3000.17 and 3000.18
            menu = MENU.replace("│ /usage ", f"{mark} /usage ")
            self.assertTrue(devin_screen.menu_ok(menu))
            unmarked = menu.replace(f"{mark} /usage ", "  /usage ")
            for mutated in (unmarked,                                                  # nothing marked
                            menu.replace("  /example-skill ", "│ /example-skill "),    # two marked
                            menu.replace("  /example-skill ", "┃ /example-skill "),
                            unmarked.replace("  /example-skill ", f"{mark} /example-skill "),  # the skill row is marked
                            menu.replace("❭ /usage", "❭ /usag"), menu.replace("❭ /usage", "❭ /usage x"),
                            menu.replace(f"{mark} /usage ", f"{mark} /usage-x "),
                            menu.replace(f"{mark} /usage ", "○ /usage ")):
                self.assertFalse(devin_screen.menu_ok(mutated))

    def test_a_sent_command_above_the_input_is_not_a_menu_row(self):
        for mark in ("│", "┃"):
            echo = echo_with(mark)
            self.assertTrue(f"\n{mark} /usage\n" in echo and "\n❭ /usage\n" in echo)
            self.assertFalse(devin_screen.menu_ok(echo))

    def test_the_real_panel_parses_to_the_two_windows(self):
        outcome, data = devin_screen.parse_screen(PANEL, NOW)
        self.assertEqual(outcome, "ok")
        self.assertEqual(data, {"windows": [
            {"key": "daily", "used_percent": 0,
             "resets_at_ms": (NOW_MS + (23 * 60 + 25) * 60_000) // 60_000 * 60_000},
            {"key": "weekly", "used_percent": 0,
             "resets_at_ms": (NOW_MS + (4 * 24 + 23) * 3_600_000) // 60_000 * 60_000}]})

    def test_every_accepted_duration_form(self):
        for text, minutes in (("23h 25m", 1405), ("4d 23h", 7140), ("5m", 5), ("0m", 0), ("2d", 2880),
                              ("7h", 420), ("1d 0h", 1440), ("0h 59m", 59)):
            with self.subTest(text=text):
                outcome, data = devin_screen.parse_screen(panel_with(daily=f"10% used · resets in {text}"), NOW)
                self.assertEqual(outcome, "ok")
                self.assertEqual(data["windows"][0]["resets_at_ms"], (NOW_MS + minutes * 60_000) // 60_000 * 60_000)

    def test_every_other_duration_is_parse_failed(self):
        for text in ("", "soon", "5", "5 m", "1w", "1d 2h 3m", "2h 5", "1h 2d", "-5m", "1d 24h", "1h 60m",
                     "32d", "99999m", "1.5h", "tomorrow", "1d  2h"):
            with self.subTest(text=text):
                self.assertEqual(devin_screen.parse_screen(panel_with(daily=f"10% used · resets in {text}"), NOW),
                                 ("parse_failed", {}))

    def test_percent_in_range_is_kept_and_out_of_range_is_never_clamped(self):
        for pct in ("0", "50", "100", "12.5", "100.00"):
            out, data = devin_screen.parse_screen(panel_with(daily=f"{pct}% used · resets in 5m"), NOW)
            self.assertEqual(out, "ok")
            self.assertEqual(data["windows"][0]["used_percent"], float(pct))
        for pct in ("101", "999", "100.5", "-1", "x", "", "5.123"):
            self.assertEqual(devin_screen.parse_screen(panel_with(weekly=f"{pct}% used · resets in 5m"), NOW),
                             ("parse_failed", {}))

    def test_a_missing_doubled_or_odd_line_is_parse_failed(self):
        for key in (" Daily", " Weekly"):
            text = "\n".join(line for line in PANEL.splitlines() if not line.startswith(key))
            self.assertEqual(devin_screen.parse_screen(text, NOW), ("parse_failed", {}))
        no_header = "\n".join(line for line in PANEL.splitlines() if line.strip() != "Usage")
        self.assertEqual(devin_screen.parse_screen(no_header, NOW), ("parse_failed", {}))
        self.assertEqual(devin_screen.parse_screen(PANEL.replace(" Usage\n", " Usage\n Usage\n", 1), NOW),
                         ("parse_failed", {}))
        self.assertEqual(devin_screen.parse_screen(
            PANEL.replace(" Weekly", " Daily   ▖  1% used · resets in 1h\n Weekly", 1), NOW), ("parse_failed", {}))
        self.assertEqual(devin_screen.parse_screen(panel_with(daily="0% used - resets in 5m"), NOW),
                         ("parse_failed", {}))

    def test_the_no_turn_trip_wire_is_ok_only_when_its_line_is_shown(self):
        turned = PANEL.replace("No usage yet in this session.", "Session used 1200 credits.")
        self.assertEqual(devin_screen.parse_screen(turned, NOW), ("unexpected_screen", {}))
        self.assertEqual(devin_screen.parse_screen("", NOW), ("unexpected_screen", {}))
        self.assertEqual(devin_screen.parse_screen(READY, NOW), ("unexpected_screen", {}))

    def test_nothing_but_picked_fields_leaves_the_parser(self):
        secret = "SCREEN-TEXT-THAT-MUST-NOT-LEAVE"
        out, data = devin_screen.parse_screen(PANEL + f"\n {secret}\n", NOW)
        self.assertEqual(out, "ok")
        self.assertNotIn(secret, json.dumps(data))
        self.assertTrue(all(set(w) == {"key", "used_percent", "resets_at_ms"} for w in data["windows"]))
        for text in (PANEL.replace("0% used", f"{secret} used"), secret):
            out, data = devin_screen.parse_screen(text, NOW)
            self.assertEqual((out != "ok", data), (True, {}))


class TrustListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = str(Path(self.tmp.name) / "home")
        Path(self.home).mkdir()

    def test_home_listed_is_ok_and_a_good_list_without_it_is_untrusted(self):
        trust_file(self.home, {"trusted_paths": ["/x/y", self.home, "/z"]})
        self.assertEqual(devin_screen.check_trust(self.home), "ok")
        trust_file(self.home, {"trusted_paths": ["/x", self.home + "/sub", self.home + "/"]})
        self.assertEqual(devin_screen.check_trust(self.home), "untrusted_folder")
        trust_file(self.home, {"trusted_paths": []})
        self.assertEqual(devin_screen.check_trust(self.home), "untrusted_folder")

    def test_a_bad_shape_is_trust_unreadable(self):
        for doc in ("", "not json", "[]", "null", "{}", '{"trusted_paths": "HOME"}', '{"trusted_paths": [1, 2]}',
                    '{"trusted_paths": ["HOME", 5]}', '{"trusted_paths": ["HOME"], "extra": 1}',
                    '{"trusted": ["HOME"]}', "{" * 100000):
            with self.subTest(doc=doc[:30]):
                trust_file(self.home, doc.replace("HOME", self.home))
                self.assertEqual(devin_screen.check_trust(self.home), "trust_unreadable")

    def test_a_missing_big_linked_or_foreign_file_is_trust_unreadable(self):
        self.assertEqual(devin_screen.check_trust(self.home), "trust_unreadable")
        trust_file(self.home, {"trusted_paths": ["/p" * 20] * 3000 + [self.home]})
        self.assertEqual(devin_screen.check_trust(self.home), "trust_unreadable")
        path = trust_file(self.home, {"trusted_paths": [self.home]})
        self.assertEqual(devin_screen.check_trust(self.home), "ok")
        with patch.object(devin_screen.os, "getuid", return_value=os.getuid() + 1):
            self.assertEqual(devin_screen.check_trust(self.home), "trust_unreadable")
        real = Path(self.tmp.name) / "elsewhere.json"
        real.write_text(json.dumps({"trusted_paths": [self.home]}))
        path.unlink()
        path.symlink_to(real)
        self.assertEqual(devin_screen.check_trust(self.home), "trust_unreadable")

    def test_the_source_opens_one_file_and_names_no_login_path(self):
        source = (ROOT / "usage_service/devin_screen.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and ast.unparse(n.func).split(".")[-1] in {"open", "listdir", "scandir", "walk", "glob",
                                                              "read_text", "iterdir"}]
        # Only the trust list is opened here. The two .isfile/.isdir probes open nothing.
        self.assertEqual(calls, ["os.open"])
        code = [n.value.lower() for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and len(n.value) < 120]
        for banned in ("credentials", "oauth", "auth.json", "token", "cookie", ".config", "secret"):
            self.assertFalse(any(banned in value for value in code), banned)


class ScreenDriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = str(Path(self.tmp.name) / "home")
        Path(self.home).mkdir()
        self.program = Path(self.home) / "devin-fake"
        self.program.write_text("#!/bin/sh\n")
        self.program.chmod(0o755)
        trust_file(self.home, {"trusted_paths": [self.home]})

    def read(self, fake, **extra):
        return devin_screen.read(str(self.program), self.home, {"HOME": self.home}, tmux="/usr/bin/tmux", now=NOW,
                                 run=fake, sleep=fake.sleep, clock=fake.clock, socket="test-socket", **extra)

    def test_a_full_read_types_only_the_one_command_and_quits_after_the_one_enter(self):
        fake = FakeTmux([READY, READY, MENU, MENU, PANEL, PANEL])
        outcome, data = self.read(fake)
        self.assertEqual(outcome, "ok")
        self.assertEqual([w["key"] for w in data["windows"]], ["daily", "weekly"])
        self.assertEqual(fake.keys(), [("literal", "/usage"), ("key", "Enter"), ("key", "Escape"),
                                       ("key", "C-c"), ("key", "C-c")])
        self.assertEqual(fake.subs()[-1], "kill-server")
        self.assertTrue(set(fake.subs()) <= set(devin_screen.SUBCOMMANDS))
        for call in fake.calls:
            self.assertEqual(call[:5], ["/usr/bin/tmux", "-L", "test-socket", "-f", "/dev/null"])

    def test_the_trip_wire_turns_a_panel_with_a_turn_into_unexpected_screen(self):
        turned = PANEL.replace("No usage yet in this session.", "Session: 3 units used.")
        fake = FakeTmux([READY, READY, MENU, MENU, turned, turned])
        self.assertEqual(self.read(fake), ("unexpected_screen", {}))

    def test_the_screen_trust_question_is_never_answered(self):
        fake = FakeTmux([TRUST])
        self.assertEqual(self.read(fake), ("untrusted_folder", {}))
        self.assertEqual(fake.keys(), [])
        self.assertEqual(fake.subs()[-1], "kill-server")

    def test_a_wrong_menu_row_gets_no_enter_and_no_quit_key(self):
        wrong = MENU.replace("│ /usage ", "  /usage ").replace("  /example-skill ", "│ /example-skill ")
        for screen in (wrong, echo_with("┃")):
            fake = FakeTmux([READY, READY, screen])
            self.assertEqual(self.read(fake), ("unexpected_screen", {}))
            self.assertNotIn(("key", "Enter"), fake.keys())
            self.assertEqual(fake.subs()[-1], "kill-server")

    def test_an_unknown_screen_is_unexpected_and_a_blank_one_is_a_timeout(self):
        self.assertEqual(self.read(FakeTmux(["A new version is available.\n  Press y to update now\n"])),
                         ("unexpected_screen", {}))
        self.assertEqual(self.read(FakeTmux([""])), ("timeout", {}))

    def test_the_whole_read_is_bounded_when_every_call_is_slow(self):
        # Auth took 14 s of the one deadline, then every tmux call takes 4.9 s of fake time.
        fake = FakeTmux([READY, READY, MENU, MENU, MENU], latency=4.9)
        deadline = devin_screen.new_deadline(fake.clock)
        fake.t = 14.0
        outcome = devin_screen.read(str(self.program), self.home, {"HOME": self.home}, tmux="/usr/bin/tmux",
                                    now=NOW, run=fake, sleep=fake.sleep, clock=fake.clock, socket="test-socket",
                                    deadline=deadline)
        self.assertEqual(outcome[0], "timeout")
        work_end = deadline - devin_screen.CLEANUP_RESERVE
        for sub, start, timeout in fake.timing:
            if sub != "kill-server":
                self.assertLessEqual(start + timeout, work_end + 1e-9, (sub, start, timeout))
        kills = [(start, timeout) for sub, start, timeout in fake.timing if sub == "kill-server"]
        self.assertEqual(len(kills), 1)
        self.assertLessEqual(kills[0][0], deadline)
        self.assertLess(kills[0][0] + kills[0][1], 75 - 5)
        self.assertLess(fake.t, 75 - 5)
        self.assertLess(devin_screen.WHOLE_SECONDS + 15, 75)  # a worst-case auth call still leaves the reserve
        self.assertFalse({("key", "Escape"), ("key", "C-c")} & set(fake.keys()))  # no verified panel, no quit key

    def test_the_reserve_skips_the_polite_quit_for_an_immediate_kill(self):
        fake = FakeTmux([READY, READY, MENU, MENU, PANEL, PANEL])
        deadline = devin_screen.new_deadline(fake.clock)
        orig = fake.__call__

        def run(argv, **kw):
            result = orig(argv, **kw)
            if argv[5] == "send-keys" and argv[-1] == "Enter":
                fake.t = deadline - devin_screen.CLEANUP_RESERVE + 0.5  # the panel is drawn, the reserve begins
            return result
        outcome = devin_screen.read(str(self.program), self.home, {"HOME": self.home}, tmux="/usr/bin/tmux",
                                    now=NOW, run=run, sleep=fake.sleep, clock=fake.clock, socket="test-socket",
                                    deadline=deadline)
        self.assertEqual(outcome[0], "timeout")
        self.assertEqual(fake.keys(), [("literal", "/usage"), ("key", "Enter")])
        self.assertEqual(fake.subs()[-1], "kill-server")

    def test_a_capture_that_comes_back_after_the_deadline_is_never_accepted(self):
        fake = FakeTmux([READY, READY, MENU, MENU, PANEL, PANEL], honor=False)
        deadline = devin_screen.new_deadline(fake.clock)
        orig = fake.__call__

        def run(argv, **kw):
            if argv[5] == "capture-pane" and fake.n == 4:  # the first panel capture is slow and late
                fake.t = deadline - devin_screen.CLEANUP_RESERVE - 1
                fake.latency = 3.0
            return orig(argv, **kw)
        outcome = devin_screen.read(str(self.program), self.home, {"HOME": self.home}, tmux="/usr/bin/tmux",
                                    now=NOW, run=run, sleep=fake.sleep, clock=fake.clock, socket="test-socket",
                                    deadline=deadline)
        self.assertEqual(outcome, ("timeout", {}))
        self.assertNotIn(("key", "Escape"), fake.keys())

    def test_a_trust_question_after_enter_gets_no_key_at_all(self):
        fake = FakeTmux([READY, READY, MENU, MENU, TRUST])
        self.assertEqual(self.read(fake), ("untrusted_folder", {}))
        self.assertEqual(fake.keys(), [("literal", "/usage"), ("key", "Enter")])
        self.assertEqual(fake.subs()[-1], "kill-server")

    def test_a_timeout_or_an_unexpected_panel_gets_no_quit_key(self):
        for screens in ([READY, READY, MENU, MENU, READY],
                        [READY, READY, MENU, MENU] + [PANEL.replace("No usage yet in this session.", "Used 3.")] * 2):
            fake = FakeTmux(screens)
            self.assertNotEqual(self.read(fake)[0], "ok")
            self.assertEqual(fake.keys(), [("literal", "/usage"), ("key", "Enter")])
            self.assertEqual(fake.subs()[-1], "kill-server")

    def test_a_failed_kill_server_falls_back_to_the_pane_process_group_and_keeps_the_socket(self):
        killed, removed = [], []

        def run(argv, **kw):
            if argv[5] == "list-panes":
                return "ran", b"4242\n"
            if argv[5] == "kill-server":
                return "failed", b""
            return "ran", b""
        with patch.object(devin_screen.os, "kill"), \
             patch.object(devin_screen.os, "getpgid", return_value=4242), \
             patch.object(devin_screen.os, "killpg", side_effect=lambda *a: killed.append(a)), \
             patch.object(devin_screen, "server_gone", return_value=False), \
             patch.object(devin_screen, "remove_socket", side_effect=lambda *a: removed.append(a)):
            fake = FakeTmux([""])
            outcome = devin_screen.run_screen("/usr/bin/tmux", str(self.program), self.home, run=run,
                                              environ={}, socket="s", sleep=fake.sleep, clock=fake.clock)
        self.assertEqual(outcome[0], "timeout")  # a blank screen never becomes a panel
        self.assertEqual(killed[0][0], 4242)
        self.assertEqual(removed, [])  # the server was not proven gone: the socket stays

    def test_the_socket_is_removed_only_once_the_server_is_proven_gone(self):
        removed = []
        with patch.object(devin_screen, "server_gone", return_value=True), \
             patch.object(devin_screen, "remove_socket", side_effect=lambda *a: removed.append(a)):
            fake = FakeTmux([""])
            devin_screen.run_screen("/usr/bin/tmux", str(self.program), self.home,
                                    run=lambda argv, **kw: ("ran", b""), environ={}, socket="s",
                                    sleep=fake.sleep, clock=fake.clock)
        self.assertEqual(len(removed), 1)

    def test_the_pane_gets_the_auth_calls_search_path_and_no_other_variable(self):
        fake = FakeTmux([READY, READY, MENU, MENU, PANEL, PANEL])
        devin_screen.read(str(self.program), self.home, {"HOME": self.home, "PATH": "/opt/node/bin:/usr/bin",
                                                          "SECRET_TOKEN": "x"},
                          tmux="/usr/bin/tmux", now=NOW, run=fake, sleep=fake.sleep, clock=fake.clock, socket="s")
        new_session = next(c for c in fake.calls if c[5] == "new-session")
        pane = [a for a in new_session if "=" in a and not a.startswith("-")]
        self.assertIn("PATH=/opt/node/bin:/usr/bin", pane)
        self.assertFalse(any("SECRET" in a for a in new_session))
        self.assertEqual(sorted(a.split("=")[0] for a in pane),
                         ["HOME", "LANG", "LOGNAME", "PATH", "SHELL", "TERM", "USER"])

    def test_the_reset_clock_is_the_time_of_the_accepted_capture_not_of_the_cleanup(self):
        stamps = []

        class Clock:
            @staticmethod
            def now(tz=None):
                stamps.append(len(stamps))
                return NOW + timedelta(minutes=len(stamps) - 1)
        fake = FakeTmux([READY, READY, MENU, MENU, PANEL, PANEL])
        with patch.object(devin_screen, "datetime", Clock):
            outcome, data = devin_screen.read(str(self.program), self.home, {"HOME": self.home},
                                              tmux="/usr/bin/tmux", run=fake, sleep=fake.sleep,
                                              clock=fake.clock, socket="s")
        self.assertEqual(outcome, "ok")
        accepted = NOW + timedelta(minutes=5)  # the sixth capture is the second equal panel
        expected = (int(accepted.timestamp() * 1000) + 1405 * 60_000) // 60_000 * 60_000
        self.assertEqual(data["windows"][0]["resets_at_ms"], expected)

    def test_a_tmux_that_fails_is_a_named_outcome_and_the_server_is_still_killed(self):
        for status, outcome in (("timeout", "timeout"), ("failed", "command_failed"), ("too_large", "output_too_large")):
            calls = []

            def run(argv, **kw):
                calls.append(argv[5])
                return status, b""
            self.assertEqual(devin_screen.run_screen("/usr/bin/tmux", str(self.program), self.home, run=run,
                                                     environ={}, socket="s"), (outcome, "", None))
            self.assertEqual(calls[-1], "kill-server")

    def test_a_program_that_is_not_there_is_no_program_and_nothing_starts_tmux(self):
        calls = []
        outcome, _, _ = devin_screen.run_screen("/usr/bin/tmux", self.home + "/missing", self.home,
                                                run=lambda argv, **kw: calls.append(argv) or ("ran", b""), socket="s")
        self.assertEqual((outcome, calls), ("no_program", []))

    def test_an_untrusted_or_unreadable_list_never_starts_tmux(self):
        for doc, outcome in ((None, "trust_unreadable"), ("[]", "trust_unreadable"),
                             ('{"trusted_paths": []}', "untrusted_folder")):
            trust_file(self.home, doc if doc is not None else "x")
            if doc is None:
                (Path(self.home) / devin_screen.TRUST_FILE).unlink()
            fake = FakeTmux([READY])
            self.assertEqual(self.read(fake), (outcome, {}))
            self.assertEqual(fake.calls, [])

    def test_no_tmux_and_windows_start_nothing(self):
        fake = FakeTmux([READY])
        with patch.object(devin_screen, "find_tmux", return_value=None):
            self.assertEqual(devin_screen.read(str(self.program), self.home, {}, run=fake), ("no_tmux", {}))
        with patch.object(devin_screen.os, "name", "nt"):
            self.assertEqual(devin_screen.read(str(self.program), self.home, {}, tmux="/x/tmux", run=fake),
                             ("unsupported_os", {}))
        self.assertEqual(fake.calls, [])

    def test_a_reader_that_throws_answers_command_failed(self):
        def boom(*a, **k):
            raise RuntimeError("scripted")
        with patch.object(devin_screen, "run_screen", boom):
            self.assertEqual(devin_screen.read(str(self.program), self.home, {}, tmux="/usr/bin/tmux"),
                             ("command_failed", {}))

    def test_the_runner_maps_the_supervisor_results(self):
        def run(result):
            with patch.object(devin_screen.process_supervisor, "run_bounded", return_value=result):
                return devin_screen.run_tmux(["/usr/bin/tmux"], cwd="/", timeout=5, cap=10, environ={})
        self.assertEqual(run(Result(0, stdout=b"ok")), ("ran", b"ok"))
        self.assertEqual(run(Result(None, error=TIMEOUT)), ("timeout", b""))
        self.assertEqual(run(Result(1)), ("failed", b""))
        self.assertEqual(run(Result(0, stdout=b"x" * 11)), ("too_large", b""))

    @unittest.skipUnless(os.access("/usr/bin/tmux", os.X_OK), "tmux is missing")
    def test_end_to_end_with_real_tmux_and_a_stub_cli_on_a_private_socket(self):
        import subprocess
        import sys
        import textwrap
        stub = Path(self.home) / "stub-devin"
        shots = {}
        for name, text in (("ready", READY), ("typed", MENU), ("panel", PANEL)):
            shots[name] = str(Path(self.home) / f"{name}.txt")
            Path(shots[name]).write_text(text, encoding="utf-8")
        stub.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import sys, termios, tty, time
            def show(path):
                sys.stdout.write("\\x1b[2J\\x1b[H" + open(path, encoding="utf-8").read().replace("\\n", "\\r\\n"))
                sys.stdout.flush()
            tty.setcbreak(sys.stdin.fileno())
            show({shots['ready']!r})
            typed = ""
            while True:
                ch = sys.stdin.read(1)
                if ch in ("\\r", "\\n"):
                    show({shots['panel']!r})
                elif ch == "\\x1b" or ch == "\\x03":
                    break
                else:
                    typed += ch
                    if typed == "/usage":
                        show({shots['typed']!r})
            """))
        stub.chmod(0o755)
        sock = f"tern-usage-test-{os.getpid()}"
        env = {"HOME": self.home, "PATH": "/usr/bin:/bin"}
        pidfile = Path(self.home) / "stub.pid"
        stub.write_text(stub.read_text().replace(
            "tty.setcbreak(", f"open({str(pidfile)!r}, 'w').write(str(__import__('os').getpid()))\ntty.setcbreak(", 1))
        try:
            with patch.object(devin_screen, "POLL_SECONDS", 0.05), patch.object(devin_screen, "READY_SECONDS", 8):
                outcome, data = devin_screen.read(str(stub), self.home, env, now=NOW, socket=sock)
            # Asserted BEFORE this test's own emergency cleanup: the run left no server, no pane, no socket.
            listing = subprocess.run(["/usr/bin/tmux", "-L", sock, "-f", "/dev/null", "list-panes", "-a"],
                                     capture_output=True)
            self.assertNotEqual(listing.returncode, 0, "the tmux server is still running")
            self.assertTrue(devin_screen.server_gone(sock, env))
            pid = int(pidfile.read_text())
            with self.assertRaises(OSError, msg="the pane process is still running"):
                os.kill(pid, 0)
            self.assertFalse((Path(f"/tmp/tmux-{os.getuid()}") / sock).exists())
        finally:
            subprocess.run(["/usr/bin/tmux", "-L", sock, "-f", "/dev/null", "kill-server"], capture_output=True)
        self.assertEqual(outcome, "ok")
        self.assertEqual([w["key"] for w in data["windows"]], ["daily", "weekly"])


class AuthStatusTests(unittest.TestCase):
    """Identity and plan from the text of `devin auth status`, on every OS."""

    class IO:
        def __init__(self, text):
            self.text, self.commands = text, []

        def run_text(self, argv, env):
            self.commands.append(list(argv))
            if isinstance(self.text, Exception):
                raise self.text
            return self.text

    ENV = {"HOME": "/home/user", "USAGE_SOURCE_KIND": "devin"}

    def collect(self, text, **env):
        return providers.collect("devin", Path("/home/user"), {**self.ENV, **env}, self.IO(text))

    def test_logged_in_gives_the_address_and_the_plan_and_nothing_else(self):
        io = self.IO(AUTH_OK)
        result = providers.collect("devin", Path("/home/user"), dict(self.ENV), io)
        self.assertEqual(result, {"principal": EMAIL, "principal_kind": "email", "label": EMAIL, "plan": "Pro"})
        self.assertEqual(io.commands, [["devin", "auth", "status"]])
        self.assertNotIn("credentials", json.dumps(result))
        self.assertEqual(helper.project_metadata(result, set())["plan"], "Pro")

    def test_the_tier_is_the_plan_when_the_plan_line_is_absent(self):
        self.assertEqual(self.collect(AUTH_OK.replace("  Plan:              Pro\n", ""))["plan"], "Pro")

    def test_only_a_recognised_plan_name_becomes_a_fixed_label(self):
        for given, label in (("Pro", "Pro"), ("Devin Pro", "Pro"), ("devin max", "Max"), ("Free", "Free"),
                             ("Teams", "Teams"), ("Devin Enterprise", "Enterprise")):
            with self.subTest(plan=given):
                text = AUTH_OK.replace("  Plan:              Pro\n", f"  Plan:              {given}\n")
                self.assertEqual(self.collect(text)["plan"], label)

    def test_an_email_shaped_or_random_plan_is_omitted_and_the_account_stays(self):
        for given in ("someone@example.com", "sk-live-9f8a7b6c5d4e3f2a1b0c", "Pro plus extra words", "Prox"):
            with self.subTest(plan=given):
                text = AUTH_OK.replace("  Plan:              Pro\n", f"  Plan:              {given}\n") \
                              .replace("  Tier:              Devin Pro\n", f"  Tier:              {given}\n")
                result = self.collect(text)
                self.assertNotIn("plan", result)
                self.assertEqual(result["principal"], EMAIL)
                self.assertNotIn(given, json.dumps(helper.project_metadata(result, set())))

    def test_a_status_with_no_plan_or_tier_still_has_an_identity(self):
        text = AUTH_OK.replace("  Plan:              Pro\n", "").replace("  Tier:              Devin Pro\n", "")
        self.assertNotIn("plan", self.collect(text))

    def test_logged_out_missing_email_and_garbage_are_unknown(self):
        for text in (AUTH_OUT, "", "Logged out\n", "Error: boom\n", AUTH_OK.replace(f"  Email:             {EMAIL}\n", ""),
                     AUTH_OK.replace(EMAIL, "not-an-address"),
                     AUTH_OK.replace("Logged in (via Devin).", "Hello"), RuntimeError("boom")):
            with self.subTest(text=str(text)[:30]):
                with self.assertRaises(ValueError) as raised:
                    self.collect(text)
                self.assertEqual(str(raised.exception), providers.UNKNOWN)

    def test_a_field_in_the_wrong_block_is_not_taken(self):
        text = AUTH_OK.replace("User:\n", "Other:\n")
        with self.assertRaises(ValueError):
            self.collect(text)

    def test_the_wrong_kind_or_home_cannot_borrow_the_identity(self):
        for context in ({"USAGE_SOURCE_KIND": "muse"}, {"HOME": "/different/user"}):
            with self.assertRaises(ValueError):
                self.collect(AUTH_OK, **context)


class HelperRunTests(unittest.TestCase):
    """Drive the helper's real entry point with only the two process boundaries faked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.program = self.home / ".local/bin/devin"
        self.program.parent.mkdir(parents=True)
        self.program.write_text("#!/bin/sh\n")
        self.program.chmod(0o755)
        trust_file(self.home, {"trusted_paths": [str(self.home)]})
        self.auth_calls = []

    def run_reader(self, auth, screens, tmux="/usr/bin/tmux", command=None, now_ms=NOW_MS):
        fake = FakeTmux(screens)

        def fake_run(argv, env, cwd, timeout, input_bytes=None):
            self.auth_calls.append({"argv": list(argv), "env": dict(env), "timeout": timeout})
            return auth

        request = {"version": 1, "provider": "devin", "kind": "devin"}
        if command is not None:
            request["command"] = command
        with patch.object(helper, "source_identity", return_value={"source_uid": "1000"}), \
             patch.object(helper, "current_home", return_value=self.home), \
             patch.object(helper, "profile_environment", return_value={"HOME": str(self.home), "PATH": "/bin"}), \
             patch.object(helper, "resolve_executable", return_value=str(self.program)), \
             patch.object(helper, "run_bounded", side_effect=fake_run), \
             patch.object(devin_screen, "find_tmux", return_value=tmux), \
             patch.object(devin_screen, "run_tmux", fake), \
             patch.object(devin_screen.time, "sleep", fake.sleep), \
             patch.object(devin_screen.time, "monotonic", fake.clock), \
             patch.object(devin_screen, "datetime", wraps=datetime) as clock, \
             patch("metadata_providers.time.time", return_value=now_ms / 1000):
            clock.now.return_value = NOW
            response = readers.handle({"request": request, "selectors": {}})
        return response, fake

    def ok(self, text=AUTH_OK):
        return Result(0, stdout=text.encode())

    def test_identity_plan_and_both_windows_with_the_exact_auth_argv(self):
        response, fake = self.run_reader(self.ok(), [READY, READY, MENU, MENU, PANEL, PANEL])
        self.assertNotIn("error", response)
        self.assertEqual(response["metadata"], {"principal": EMAIL, "principal_kind": "email",
                                                "label": EMAIL, "plan": "Pro"})
        windows = {w["key"]: w for w in response["usage"]["windows"]}
        self.assertEqual(set(windows), {"daily", "seven_day"})
        self.assertEqual([windows[k]["window_duration_mins"] for k in ("daily", "seven_day")], [1440, 10080])
        self.assertEqual((windows["daily"]["used"], windows["daily"]["remaining"]), (0, 100))
        self.assertTrue(all(w["pool"] == "default" and w["resets_at_ms"] % 60_000 == 0 for w in windows.values()))
        self.assertEqual(windows["daily"]["resets_at_ms"], (NOW_MS + 1405 * 60_000) // 60_000 * 60_000)
        # One auth-status process for identity and quota together.
        self.assertEqual([c["argv"] for c in self.auth_calls], [[str(self.program), "auth", "status"]])
        self.assertEqual(self.auth_calls[0]["timeout"], 15)
        # No model turn: the only text typed is /usage.
        self.assertEqual([k for k in fake.keys() if k[0] == "literal"], [("literal", "/usage")])

    def test_a_used_percent_becomes_used_and_remaining(self):
        panel = panel_with(daily="37.5% used · resets in 2h 5m", weekly="80% used · resets in 1d 1h")
        response, _ = self.run_reader(self.ok(), [READY, READY, MENU, MENU, panel, panel])
        windows = {w["key"]: w for w in response["usage"]["windows"]}
        self.assertEqual((windows["daily"]["used"], windows["daily"]["remaining"]), (37.5, 62.5))
        self.assertEqual((windows["seven_day"]["used"], windows["seven_day"]["remaining"]), (80, 20))

    def test_no_tmux_keeps_the_account_and_reports_the_quota_as_not_reported(self):
        response, fake = self.run_reader(self.ok(), [READY], tmux=None)
        self.assertNotIn("error", response)
        self.assertEqual(response["metadata"]["principal"], EMAIL)
        self.assertEqual(response["usage"]["windows"], [])
        self.assertEqual(response["usage"]["unavailable_reason"], "not_reported")
        self.assertEqual(fake.calls, [])

    def test_windows_keeps_the_account_and_never_starts_tmux(self):
        fake = FakeTmux([READY])
        with patch.object(devin_screen.os, "name", "nt"):
            outcome = devin_screen.read(str(self.program), str(self.home), {}, tmux="/x/tmux", run=fake)
        self.assertEqual(outcome, ("unsupported_os", {}))
        self.assertEqual(providers.DEVIN_REASONS["unsupported_os"], "not_reported")
        self.assertEqual(fake.calls, [])

    def test_each_screen_failure_is_a_reason_and_never_fails_the_account(self):
        cases = {"untrusted": ({"trusted_paths": []}, [READY], "not_reported"),
                 "turn": (None, [READY, READY, MENU, MENU, PANEL.replace("No usage yet in this session.", "Used 3."),
                                 PANEL.replace("No usage yet in this session.", "Used 3.")], "unparsed")}
        for name, (trust, screens, reason) in cases.items():
            with self.subTest(case=name):
                if trust is not None:
                    trust_file(self.home, trust)
                response, _ = self.run_reader(self.ok(), screens)
                self.assertNotIn("error", response)
                self.assertEqual(response["metadata"]["principal"], EMAIL)
                self.assertEqual((response["usage"]["windows"], response["usage"]["unavailable_reason"]), ([], reason))
                trust_file(self.home, {"trusted_paths": [str(self.home)]})

    def test_not_logged_in_is_a_plain_state_with_no_account_and_no_bars(self):
        response, fake = self.run_reader(self.ok(AUTH_OUT), [READY])
        self.assertNotIn("error", response)
        self.assertNotIn("metadata", response)
        self.assertEqual(response["usage"]["windows"], [])
        self.assertEqual(response["usage"]["unavailable_reason"], "local_login_unavailable")
        self.assertEqual(fake.calls, [])

    def test_a_logged_in_status_without_an_address_still_reads_the_bars(self):
        text = AUTH_OK.replace(f"  Email:             {EMAIL}\n", "")
        response, _ = self.run_reader(self.ok(text), [READY, READY, MENU, MENU, PANEL, PANEL])
        self.assertNotIn("metadata", response)
        self.assertEqual(len(response["usage"]["windows"]), 2)

    def test_a_failing_or_garbled_auth_command_is_a_fixed_error(self):
        secret = "SYNTHETIC-RAW-OUTPUT-MARKER"
        for result in (Result(None, stdout=secret.encode(), error=TIMEOUT), Result(None, stdout=secret.encode(), error=UNAVAILABLE),
                       Result(0, stdout=b"\xff\xfe" + secret.encode()), Result(0, stdout=b"x" * (65 * 1024))):
            with self.subTest(result=repr(result)[:40]):
                response, fake = self.run_reader(result, [READY])
                self.assertEqual(response["error"], "source_usage_unavailable")
                self.assertNotIn(secret, json.dumps(response))
                self.assertEqual(fake.calls, [])

    def test_only_devins_own_signed_out_text_is_signed_out(self):
        # The real runner gives a non-zero exit the error UNAVAILABLE, with the text beside it.
        for result in (Result(1, stdout=AUTH_OUT.encode(), error=UNAVAILABLE),
                       Result(1, stdout=b"SYNTHETIC-RAW-OUTPUT-MARKER", error=UNAVAILABLE),
                       Result(0, stdout=b"SYNTHETIC-RAW-OUTPUT-MARKER"), Result(0, stdout=b""),
                       Result(0, stdout=b"Logged in status unknown\n"),
                       Result(0, stdout=b"Not logged into the organization.\n"),
                       Result(0, stdout=b"Logged in (via  ).\n"),
                       Result(0, stdout=b"Logged in (via Devin).\x0bEmail: x\n")):
            with self.subTest(result=repr(result)[:50]):
                response, fake = self.run_reader(result, [READY])
                self.assertEqual(response["error"], "source_usage_unavailable")
                self.assertNotIn("SYNTHETIC-RAW-OUTPUT-MARKER", json.dumps(response))
                self.assertEqual(fake.calls, [])

    def test_the_response_never_carries_the_screen_or_the_status_text(self):
        response, _ = self.run_reader(self.ok(), [READY, READY, MENU, MENU, PANEL, PANEL])
        text = json.dumps(response)
        for leaked in ("Example Person", "user-0123456789abcdef", "credentials", "Devin CLI", "team-1"):
            self.assertNotIn(leaked, text)


class PaneEnvironmentTests(unittest.TestCase):
    def test_the_pane_keeps_the_auth_calls_search_path_even_with_non_ascii_folders(self):
        path = "/home/j\u00f6rg/.local/bin:/home/j\u00f6rg/.bun/bin:/usr/bin:/bin"
        self.assertIn("PATH=" + path, devin_screen.pane_environment("/home/j\u00f6rg", path))

    def test_a_path_with_a_semicolon_falls_back_to_the_fixed_default(self):
        env = devin_screen.pane_environment("/home/user", "/opt/j\u00f6rg/bin:/usr/bin;")
        self.assertIn("PATH=/home/user/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin", env)

    def test_a_path_with_a_control_character_falls_back_to_the_fixed_default(self):
        env = devin_screen.pane_environment("/home/user", "/bin\n/evil")
        self.assertIn("PATH=/home/user/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin", env)


class DevinWiringTests(unittest.TestCase):
    def test_provider_tables_carry_devin(self):
        self.assertEqual(profiles.KINDS["devin"], "devin")
        self.assertEqual(spawn_roster.provider("Devin"), "devin")
        self.assertIn("devin", helper.KINDS)
        self.assertIn("devin", helper.PROVIDERS)
        self.assertEqual(helper.PROFILE_SELECTORS["devin"], frozenset({"TZ"}))
        self.assertIn(("devin", "auth", "status"), helper.TEXT_COMMANDS)
        self.assertNotIn(("devin", "auth", "status"), helper.COMMANDS)
        self.assertIn("usage_service/devin_screen.py", profiles.BUNDLE)

    def test_a_spawn_record_with_provider_devin_resolves_to_kind_devin(self):
        command = "/home/user/.local/bin/devin"
        entry = {"id": "devin-work", "provider": "Devin", "account_label": "Work", "user": "fixture-one",
                 "backend": "local-terminal", "enabled": True, "include_all": True, "duplicate_policy": "skip",
                 "placement": "tab", "command": command, "arguments": []}
        authority = {"version": 3, "namespace": "host-1-00000001-00000002-00000003-4", "next_authority": 2,
                     "host_key": "host:fixture", "config_revision": 0, "sessions": {}, "reviewed_sources": {},
                     "config": {"schema": 2, "hosts": {"host:fixture": {"schema": 2, "agents": [entry]}}}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kv.json"
            path.write_text(json.dumps({"authority": authority}))
            with patch.object(spawn_roster, "_uid", return_value="2001"), \
                 patch.object(spawn_roster, "source_identity",
                              return_value={"source_uid": "2001", "source_user": "fixture-one"}):
                result, definitions = spawn_roster.read_roster(path, "installation-one")
        account = result["scopes"][0]["accounts"][0]
        self.assertEqual((account["provider"], account["provider_label"]), ("devin", "Devin"))
        self.assertEqual(definitions[0]["provider"], "devin")
        self.assertEqual(profiles.KINDS[definitions[0]["provider"]], "devin")
        request = {"version": 1, "provider": "devin", "kind": "devin", "command": command}
        self.assertEqual(helper.validate_request(request)["kind"], "devin")

    def test_a_custom_launch_command_must_be_devin(self):
        with self.assertRaises(helper.SafeError):
            helper.validate_request({"version": 1, "provider": "devin", "kind": "devin", "command": "/bin/sh"})

    def test_the_profile_takes_only_a_zone_selector(self):
        with self.assertRaises(helper.SafeError):
            helper.validate_selectors("devin", {"XDG_CONFIG_HOME": "/x"})
        self.assertEqual(helper.validate_selectors("devin", {"TZ": "Europe/London"}), {"TZ": "Europe/London"})

    def test_only_the_approved_text_argv_runs_and_the_json_door_stays_json_only(self):
        io = helper.SourceIO(Path("/source"), {"HOME": "/source"})
        for argv in (["devin", "auth", "login"], ["devin", "auth", "status", "--json"], ["devin"],
                     ["devin", "-p", "hi"], ["sh", "-c", "id"]):
            with self.assertRaises(helper.SafeError):
                io.run_text(argv, None)
        with self.assertRaises(helper.SafeError):
            io.run_json(["devin", "auth", "status"], None)
        with self.assertRaises(helper.SafeError):
            io.run_text(["devin", "auth", "status"], {"HOME": "/elsewhere"})

    def test_the_closed_tables_of_the_screen_reader(self):
        self.assertEqual(devin_screen.TYPED, frozenset({"/usage"}))
        self.assertEqual(devin_screen.KEYS, ("Enter", "Escape", "C-c"))
        self.assertEqual(len(devin_screen.SUBCOMMANDS), 5)

    def test_luau_tables_name_devin(self):
        expected = {
            "metadata_runner.luau": "devin = true",
            "window.luau": 'devin = "Devin"',
            "host.luau": 'devin = "Devin"',
            "presentation.luau": "devin = 8",
        }
        for name, needle in expected.items():
            with self.subTest(file=name):
                self.assertIn(needle, (ROOT / name).read_text())
        host = (ROOT / "host.luau").read_text()
        labels = host[host.index("local WINDOW_LABELS"):host.index("local REASONS")]
        self.assertIn('daily = "Daily"', labels)
        self.assertIn('devin = "gauge"', (ROOT / "presentation.luau").read_text())


if __name__ == "__main__":
    unittest.main()
