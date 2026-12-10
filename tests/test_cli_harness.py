from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import claudeopen
import codexopen
import open_harness_common as common
import opencodeopen
import piopen
import qwenopen
import bench


class HarnessCommonTests(unittest.TestCase):
    def test_model_normalization_preserves_openrouter_auto(self) -> None:
        cases = {
            "openrouter/qwen/qwen3.6-plus": "qwen/qwen3.6-plus",
            "openrouter/auto": "openrouter/auto",
            "qwen/qwen3.6-plus": "qwen/qwen3.6-plus",
            "gpt-oss-120b": "gpt-oss-120b",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(common.normalize_harness_model_id(raw), expected)

    def test_openrouter_cloud_requires_full_model_id(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "full OpenRouter model ID"):
            common.validate_harness_model_id("qwen", base_url="https://openrouter.ai/api/v1")

        self.assertEqual(
            common.validate_harness_model_id("gpt-oss-120b", base_url="http://127.0.0.1:18000/v1"),
            "gpt-oss-120b",
        )

    def test_openrouter_target_env_precedence(self) -> None:
        keys = [
            common.HARNESS_OPENROUTER_API_KEY,
            common.HARNESS_OPENROUTER_BASE_URL,
            common.HARNESS_OPENROUTER_MODEL,
            common.OPENROUTER_API_KEY,
            common.OPENROUTER_BASE_URL,
            common.OPENROUTER_MODEL,
        ]
        env = {
            common.HARNESS_OPENROUTER_API_KEY: "harness-key",
            common.HARNESS_OPENROUTER_BASE_URL: "http://127.0.0.1:18000",
            common.HARNESS_OPENROUTER_MODEL: "gpt-oss-120b",
            common.OPENROUTER_API_KEY: "compat-key",
            common.OPENROUTER_BASE_URL: "https://openrouter.ai/api/v1",
            common.OPENROUTER_MODEL: "qwen/qwen3.6-plus",
        }
        with mock.patch.dict(os.environ, {k: "" for k in keys}, clear=False):
            with mock.patch.dict(os.environ, env, clear=False):
                with mock.patch.object(common, "_read_env_file", return_value={}):
                    target = common.openrouter_target()

        self.assertEqual(target.env_key_value, "harness-key")
        self.assertEqual(target.base_url, "http://127.0.0.1:18000/v1")
        self.assertEqual(target.model, "gpt-oss-120b")


class PsychoFlagTests(unittest.TestCase):
    def test_codex_psycho_adds_bypass_flag_once(self) -> None:
        flag = "--dangerously-bypass-approvals-and-sandbox"
        self.assertEqual(codexopen._with_psycho_permissions(["exec"]), ["exec", flag])
        self.assertEqual(codexopen._with_psycho_permissions(["exec", flag]), ["exec", flag])

    def test_claude_psycho_overrides_permission_mode(self) -> None:
        self.assertEqual(
            claudeopen._with_psycho_permissions(["-p", "x", "--permission-mode", "default"]),
            ["-p", "x", "--permission-mode", "bypassPermissions", "--dangerously-skip-permissions"],
        )

    def test_qwen_psycho_overrides_approval_mode(self) -> None:
        self.assertEqual(
            qwenopen._with_psycho_permissions(["--prompt", "x", "--yolo"]),
            ["--prompt", "x", "--approval-mode", "yolo"],
        )

    def test_opencode_psycho_adds_skip_permissions_once(self) -> None:
        flag = "--dangerously-skip-permissions"
        self.assertEqual(opencodeopen._with_psycho_permissions(["run", "x"]), ["run", "x", flag])
        self.assertEqual(opencodeopen._with_psycho_permissions(["run", "x", flag]), ["run", "x", flag])


class OpenCodeTests(unittest.TestCase):
    def test_opencode_model_arg_does_not_double_prefix_openrouter_auto(self) -> None:
        self.assertEqual(opencodeopen._opencode_model_arg("openrouter/auto"), "openrouter/auto")
        self.assertEqual(opencodeopen._opencode_model_arg("qwen/qwen3.6-plus"), "openrouter/qwen/qwen3.6-plus")
        self.assertEqual(opencodeopen._opencode_model_arg("gpt-oss-120b"), "openrouter/gpt-oss-120b")

    def test_native_openrouter_config_only_picks_model(self) -> None:
        payload = json.loads(opencodeopen._native_openrouter_config_content("openrouter/deepseek/deepseek-v4.1-flash"))
        self.assertEqual(payload["model"], "openrouter/deepseek/deepseek-v4.1-flash")
        self.assertNotIn("provider", payload)
        self.assertNotIn("providers", payload)

    def test_custom_endpoint_config_v2_references_key_by_env(self) -> None:
        with mock.patch.dict(os.environ, {opencodeopen.CONTEXT_ENV: "", opencodeopen.OUTPUT_ENV: ""}):
            raw = opencodeopen._custom_endpoint_config_content(
                "http://127.0.0.1:18000/v1", "gpt-oss-120b", "HARNESS_OPENROUTER_API_KEY", schema="v2"
            )
        payload = json.loads(raw)
        provider = payload["providers"][opencodeopen.CUSTOM_PROVIDER_ID]
        self.assertEqual(payload["model"], "harness/gpt-oss-120b")
        self.assertEqual(provider["settings"]["apiKey"], "{env:HARNESS_OPENROUTER_API_KEY}")
        self.assertEqual(provider["env"], ["HARNESS_OPENROUTER_API_KEY"])
        self.assertEqual(provider["models"]["gpt-oss-120b"]["limit"], {"context": 131072, "output": 16384})

    def test_custom_endpoint_config_v1_uses_old_keys(self) -> None:
        with mock.patch.dict(os.environ, {opencodeopen.CONTEXT_ENV: "65536", opencodeopen.OUTPUT_ENV: "8192"}):
            raw = opencodeopen._custom_endpoint_config_content(
                "http://127.0.0.1:18000/v1", "gpt-oss-120b", "SOME_KEY", schema="v1"
            )
        payload = json.loads(raw)
        provider = payload["provider"][opencodeopen.CUSTOM_PROVIDER_ID]
        self.assertEqual(provider["npm"], "@ai-sdk/openai-compatible")
        self.assertEqual(provider["options"]["apiKey"], "{env:SOME_KEY}")
        self.assertEqual(provider["models"]["gpt-oss-120b"]["limit"], {"context": 65536, "output": 8192})

    def test_custom_endpoint_config_never_contains_key_value(self) -> None:
        with mock.patch.dict(os.environ, {"SOME_KEY": "sk-should-not-appear"}):
            for schema in ("v1", "v2"):
                raw = opencodeopen._custom_endpoint_config_content("http://x/v1", "m", "SOME_KEY", schema=schema)
                self.assertNotIn("sk-should-not-appear", raw)

    def test_bad_limit_env_is_rejected(self) -> None:
        with mock.patch.dict(os.environ, {opencodeopen.CONTEXT_ENV: "lots"}):
            with self.assertRaisesRegex(RuntimeError, "whole number"):
                opencodeopen._custom_endpoint_config_content("http://x/v1", "m", "K")

    def test_go_model_from_profile_and_explicit(self) -> None:
        with mock.patch.dict(os.environ, {common.HARNESS_PROFILE: ""}):
            self.assertEqual(opencodeopen._resolve_go_model("", "kimi"), "opencode-go/kimi-k3.1-pro")
            self.assertEqual(opencodeopen._resolve_go_model("glm-5.4", ""), "opencode-go/glm-5.4")
            self.assertEqual(opencodeopen._resolve_go_model("opencode-go/glm-5.4", ""), "opencode-go/glm-5.4")
            with self.assertRaisesRegex(RuntimeError, "no opencode_go"):
                opencodeopen._resolve_go_model("", "free")

    def test_opencode_bin_override_is_preferred(self) -> None:
        with mock.patch.dict(os.environ, {opencodeopen.BIN_PATH_ENV: str(REPO_ROOT / "opencodeopen.py")}):
            self.assertEqual(opencodeopen._native_opencode_bin(), str(REPO_ROOT / "opencodeopen.py"))


class ProfileTests(unittest.TestCase):
    def test_profiles_file_loads_and_has_default(self) -> None:
        _, profiles = common.load_profiles()
        self.assertIn("flash", profiles)
        self.assertIsNotNone(common.default_profile())
        for prof in profiles.values():
            self.assertIn("/", prof.openrouter, prof.name)

    def test_unknown_profile_names_the_choices(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "kimi"):
            common.get_profile("nope")

    def test_model_precedence(self) -> None:
        clean = {common.HARNESS_PROFILE: "", common.HARNESS_OPENROUTER_MODEL: "", common.OPENROUTER_MODEL: ""}
        with mock.patch.dict(os.environ, clean):
            with mock.patch.object(common, "_read_env_file", return_value={}):
                # 1) --model wins over everything
                self.assertEqual(common.resolve_harness_model("z-ai/glm-5.4", profile="kimi"), "z-ai/glm-5.4")
                # 2) --profile
                self.assertEqual(common.resolve_harness_model("", profile="kimi"), "moonshotai/kimi-k3.1-pro")
                # 2b) HARNESS_PROFILE
                with mock.patch.dict(os.environ, {common.HARNESS_PROFILE: "m4"}):
                    self.assertEqual(common.resolve_harness_model(""), "minimax/minimax-m4")
                # 3) env model beats the default profile
                with mock.patch.dict(os.environ, {common.HARNESS_OPENROUTER_MODEL: "qwen/qwen4-max"}):
                    self.assertEqual(common.resolve_harness_model(""), "qwen/qwen4-max")
                # 4) default profile
                self.assertEqual(common.resolve_harness_model(""), common.default_profile().openrouter)

    def test_list_profiles_mentions_default(self) -> None:
        text = common.format_profiles()
        self.assertIn("flash", text)
        self.assertIn("default", text.lower())


class PiTests(unittest.TestCase):
    def test_build_cmd_shape(self) -> None:
        self.assertEqual(
            piopen.build_cmd("pi", "openrouter", "deepseek/deepseek-v4.1-flash", "high", ["-p", "hi"]),
            ["pi", "--provider", "openrouter", "--model", "deepseek/deepseek-v4.1-flash", "--thinking", "high", "-p", "hi"],
        )
        self.assertEqual(piopen.build_cmd("pi", "opencode-go", "glm-5.4", "", []), ["pi", "--provider", "opencode-go", "--model", "glm-5.4"])

    def test_go_model_strips_provider_prefix(self) -> None:
        with mock.patch.dict(os.environ, {common.HARNESS_PROFILE: ""}):
            self.assertEqual(piopen._go_model("opencode-go/kimi-k3.1-pro", ""), "kimi-k3.1-pro")
            self.assertEqual(piopen._go_model("", "glm"), "glm-5.4")


class BenchTests(unittest.TestCase):
    def test_parse_combo(self) -> None:
        combo = bench.parse_combo("opencode:kimi:go")
        self.assertEqual((combo.harness, combo.profile, combo.go), ("opencode", "kimi", True))
        with self.assertRaises(Exception):
            bench.parse_combo("claude:kimi:go")
        with self.assertRaises(Exception):
            bench.parse_combo("vim:kimi")

    def test_harness_cmd_includes_profile_and_prompt(self) -> None:
        cmd = bench.build_harness_cmd(bench.Combo("pi", "flash"), "fix it", allow_psycho=True)
        self.assertEqual(cmd[-3:], ["--psycho", "--print", "fix it"])
        self.assertIn("--profile", cmd)

    def test_example_tasks_load(self) -> None:
        tasks = bench.load_tasks(REPO_ROOT / "bench" / "tasks.example.json")
        self.assertGreaterEqual(len(tasks), 1)


if __name__ == "__main__":
    unittest.main()
