"""OpenCode in USAGE: provider rows and the `opencode api experimental.usage.limits` reader.

Synthetic fixtures in the observed schema only; no OpenCode process runs.
"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import provider_metadata as helper
from usage_service import profiles, readers, spawn_roster
from usage_service.process_supervisor import Result, TIMEOUT, UNAVAILABLE

ROOT = Path(__file__).resolve().parents[1]
NOW_MS = 1800000000000
ARGV = ["/source/.local/bin/opencode", "api", "experimental.usage.limits"]


def limits(rolling=17, weekly=7, monthly=3, **extra):
    go = {"rolling": {"percent": rolling, "limited": False, "resetsAt": NOW_MS + 4 * 3600_000},
          "weekly": {"percent": weekly, "limited": False, "resetsAt": NOW_MS + 3 * 86400_000},
          "monthly": {"percent": monthly, "limited": False, "resetsAt": NOW_MS + 30 * 86400_000}}
    go.update(extra)
    return {"location": {"directory": "/synthetic"},
            "data": {"workspace": {"id": "w", "name": "n", "usageURL": "https://example.test"},
                     "go": go, "budgets": []}}


class OpenCodeRunTests(unittest.TestCase):
    """Drive the helper's real entry point with only the process boundary faked."""

    def run_reader(self, result, command=None):
        calls = []

        def fake_run(argv, env, cwd, timeout, input_bytes=None):
            calls.append({"argv": list(argv), "env": dict(env), "timeout": timeout})
            return result

        request = {"version": 1, "provider": "opencode", "kind": "opencode"}
        if command is not None:
            request["command"] = command
        with patch.object(helper, "source_identity", return_value={"source_uid": "1000"}), \
             patch.object(helper, "current_home", return_value=Path("/source")), \
             patch.object(helper, "profile_environment", return_value={"HOME": "/source", "PATH": "/bin"}), \
             patch.object(helper, "resolve_executable", return_value=ARGV[0]), \
             patch.object(helper, "run_bounded", side_effect=fake_run), \
             patch("metadata_providers.time.time", return_value=NOW_MS / 1000):
            response = readers.handle({"request": request, "selectors": {}})
        return response, calls

    def ok(self, document):
        return Result(0, stdout=json.dumps(document).encode())

    def test_rolling_weekly_monthly_map_to_the_three_bars(self):
        response, calls = self.run_reader(self.ok(limits()))
        self.assertNotIn("error", response)
        self.assertNotIn("metadata", response)
        windows = {w["key"]: w for w in response["usage"]["windows"]}
        self.assertEqual(set(windows), {"five_hour", "seven_day", "monthly"})
        self.assertEqual((windows["five_hour"]["used"], windows["five_hour"]["remaining"]), (17, 83))
        self.assertEqual(windows["seven_day"]["used"], 7)
        self.assertEqual(windows["monthly"]["used"], 3)
        self.assertEqual([windows[k]["window_duration_mins"] for k in ("five_hour", "seven_day", "monthly")],
                         [300, 10080, 43200])
        # resetsAt is epoch milliseconds and is carried through unchanged.
        self.assertEqual(windows["five_hour"]["resets_at_ms"], NOW_MS + 4 * 3600_000)
        self.assertEqual(windows["monthly"]["resets_at_ms"], NOW_MS + 30 * 86400_000)
        self.assertTrue(all(w["pool"] == "default" for w in windows.values()))

    def test_exact_argv_environment_and_bound(self):
        _, calls = self.run_reader(self.ok(limits()))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["argv"], ARGV)
        self.assertEqual(calls[0]["env"]["OPENCODE_DISABLE_AUTOUPDATE"], "1")
        self.assertEqual(calls[0]["timeout"], 15)

    def test_a_limited_window_reads_as_full(self):
        document = limits()
        document["data"]["go"]["weekly"].update(percent=96, limited=True)
        response, _ = self.run_reader(self.ok(document))
        weekly = next(w for w in response["usage"]["windows"] if w["key"] == "seven_day")
        self.assertEqual((weekly["used"], weekly["remaining"]), (100, 0))

    def test_a_missing_window_is_not_invented(self):
        document = limits()
        del document["data"]["go"]["monthly"]
        response, _ = self.run_reader(self.ok(document))
        self.assertEqual({w["key"] for w in response["usage"]["windows"]}, {"five_hour", "seven_day"})

    def test_not_signed_in_is_a_plain_state_with_no_bars(self):
        response, _ = self.run_reader(self.ok({"location": {"directory": "/synthetic"}, "data": None}))
        self.assertNotIn("error", response)
        self.assertEqual(response["usage"]["windows"], [])
        self.assertEqual(response["usage"]["unavailable_reason"], "local_login_unavailable")

    def test_signed_in_without_a_go_plan_has_no_bars_and_no_crash(self):
        response, _ = self.run_reader(self.ok({"data": {"workspace": {"id": "w"}, "budgets": []}}))
        self.assertEqual(response["usage"]["windows"], [])
        self.assertEqual(response["usage"]["unavailable_reason"], "unavailable")

    def test_malformed_output_is_a_fixed_error(self):
        secret = "SYNTHETIC-RAW-OUTPUT-MARKER"
        bad = [Result(0, stdout=("not json " + secret).encode()),
               self.ok([secret]), self.ok({"data": secret}),
               self.ok(limits(rolling="12")), self.ok(limits(rolling=101)), self.ok(limits(rolling=-1)),
               self.ok(limits(rolling=True)), self.ok(limits(rolling=12.5)),
               Result(0, stdout=b"")]
        weird_reset = limits()
        weird_reset["data"]["go"]["rolling"]["resetsAt"] = 1234  # seconds-sized: not a plausible ms stamp
        bad.append(self.ok(weird_reset))
        for result in bad:
            with self.subTest(result=repr(result.stdout)[:30]):
                response, _ = self.run_reader(result)
                self.assertIn(response["error"], {"source_usage_unavailable", "unparsed"})
                self.assertNotIn("usage", response)
                self.assertNotIn(secret, json.dumps(response))

    def test_timeout_and_failure_never_carry_raw_output(self):
        secret = "SYNTHETIC-RAW-OUTPUT-MARKER"
        for result in (Result(None, stdout=secret.encode(), stderr=secret.encode(), error=TIMEOUT),
                       Result(1, stdout=secret.encode(), stderr=secret.encode(), error=UNAVAILABLE)):
            response, _ = self.run_reader(result)
            self.assertEqual(response["error"], "source_usage_unavailable")
            self.assertNotIn(secret, json.dumps(response))

    def test_a_custom_launch_command_must_be_opencode(self):
        with self.assertRaises(helper.SafeError):
            helper.validate_request({"version": 1, "provider": "opencode", "kind": "opencode", "command": "/bin/sh"})
        self.assertEqual(helper.validate_request(
            {"version": 1, "provider": "opencode", "kind": "opencode", "command": "/home/x/.local/bin/opencode"})["kind"], "opencode")

    def test_only_the_approved_argv_runs(self):
        io = helper.SourceIO(Path("/source"), {"HOME": "/source"})
        for argv in (["opencode", "run", "hi"], ["opencode", "api", "experimental.usage.limits", "--x"],
                     ["opencode", "auth", "list"]):
            with self.assertRaises(helper.SafeError):
                io.run_json(argv, None)


class OpenCodeRowTests(unittest.TestCase):
    def test_provider_tables_carry_opencode(self):
        self.assertEqual(profiles.KINDS["opencode"], "opencode")
        self.assertEqual(spawn_roster.provider("OpenCode"), "opencode")
        self.assertIn("opencode", helper.KINDS)
        self.assertIn("opencode", helper.PROVIDERS)
        self.assertEqual(helper.PROFILE_SELECTORS["opencode"], frozenset({"TZ"}))
        self.assertIn(("opencode", "api", "experimental.usage.limits"), helper.COMMANDS)

    def test_luau_tables_name_opencode(self):
        expected = {
            "metadata_runner.luau": "opencode = true",
            "window.luau": 'opencode = "OpenCode"',
            "presentation.luau": 'opencode = "provider-opencode"',
        }
        for name, needle in expected.items():
            with self.subTest(file=name):
                self.assertIn(needle, (ROOT / name).read_text())
        self.assertIn("opencode = 7", (ROOT / "presentation.luau").read_text())

    def test_host_labels_name_opencode_and_its_monthly_window(self):
        host = (ROOT / "host.luau").read_text()
        labels = host[host.index("local WINDOW_LABELS"):host.index("local REASONS")]
        self.assertIn('monthly = "Monthly"', labels)
        providers = host[host.index("local PROVIDER_LABELS"):host.index("local POOL_LABELS")]
        self.assertIn('opencode = "OpenCode"', providers)
        # Every window key the OpenCode reader emits has a heading of its own.
        for key in ("five_hour", "seven_day", "monthly"):
            self.assertIn(key + " = ", labels)

    def test_the_profile_takes_no_directory_selector(self):
        with self.assertRaises(helper.SafeError):
            helper.validate_selectors("opencode", {"XDG_CONFIG_HOME": "/x"})
        self.assertEqual(helper.validate_selectors("opencode", {"TZ": "Europe/London"}), {"TZ": "Europe/London"})


if __name__ == "__main__":
    unittest.main()
