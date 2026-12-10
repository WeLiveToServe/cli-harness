#!/usr/bin/env python3
"""
pi wrapper: launch the Pi coding agent (earendil-works/pi) on a profile model.

- Default: OpenRouter, using HARNESS_OPENROUTER_API_KEY / OPENROUTER_API_KEY.
- --go: OpenCode Go, using `pi auth login opencode-go` or OPENCODE_API_KEY.
- --profile NAME picks a model from profiles.json; --model wins over it.
- Native subcommands (auth, mcp, update, install, ...) pass through unchanged.

Pi talks to OpenRouter and OpenCode Go natively, so this wrapper only picks the
provider and model; it writes no provider config. Pi runs tools without asking
first, so run it in a container or VM for anything unattended.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import sys

from open_harness_common import (
    OPENROUTER_API_KEY,
    default_profile,
    format_profiles,
    get_profile,
    openrouter_target,
    resolve_harness_model,
    run_interactive,
    selected_profile_name,
)

NATIVE_OVERRIDE_ENV = "PI_NATIVE_CLI"
NATIVE_PASSTHROUGH = {
    "auth",
    "config",
    "install",
    "list",
    "mcp",
    "remove",
    "uninstall",
    "update",
    "--help",
    "-h",
    "--version",
    "-v",
}


def _native_pi() -> str:
    override = os.environ.get(NATIVE_OVERRIDE_ENV, "").strip()
    if override:
        return override
    return shutil.which("pi") or "pi"


def _go_model(requested_model: str, profile: str) -> str:
    if requested_model.strip():
        return requested_model.strip().removeprefix("opencode-go/")
    name = selected_profile_name(profile)
    prof = get_profile(name) if name else default_profile()
    if prof is None:
        raise RuntimeError("No --model or --profile given and profiles.json has no default profile.")
    if not prof.opencode_go:
        raise RuntimeError(f"Profile '{prof.name}' has no opencode_go model. Pick another profile or pass --model.")
    return prof.opencode_go


def build_cmd(native: str, provider: str, model: str, thinking: str, passthrough: list[str]) -> list[str]:
    cmd = [native, "--provider", provider, "--model", model]
    if thinking:
        cmd.extend(["--thinking", thinking])
    return [*cmd, *passthrough]


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--model", default="")
    parser.add_argument("--profile", default="")
    parser.add_argument("--thinking", default="")
    parser.add_argument("--list-profiles", action="store_true")
    parser.add_argument("--psycho", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args, passthrough = parser.parse_known_args()

    if args.list_profiles:
        print(format_profiles())
        return 0

    native = _native_pi()
    if passthrough and passthrough[0] in NATIVE_PASSTHROUGH and not (args.go or args.model or args.profile):
        return run_interactive([native, *passthrough], os.environ.copy())

    env = os.environ.copy()
    try:
        if args.go:
            provider = "opencode-go"
            model = _go_model(args.model, args.profile)
        else:
            target = openrouter_target()
            provider = "openrouter"
            model = resolve_harness_model(args.model, target=target, profile=args.profile)
            env[OPENROUTER_API_KEY] = target.env_key_value
    except Exception as exc:
        print(f"[pi] {exc}", file=sys.stderr)
        return 1

    cmd = build_cmd(native, provider, model, args.thinking.strip(), passthrough)

    print(f"[pi] provider={provider} model={model}", file=sys.stderr)
    if args.psycho:
        print("[pi] psycho: Pi already runs tools without approval prompts; nothing to add.", file=sys.stderr)
    print("[pi] note: Pi does not ask before running tools. Prefer a container for unattended runs.", file=sys.stderr)
    print(f"[pi] cmd={' '.join(shlex.quote(c) for c in cmd)}", file=sys.stderr)

    if args.dry_run:
        return 0

    return run_interactive(cmd, env)


if __name__ == "__main__":
    raise SystemExit(main())
