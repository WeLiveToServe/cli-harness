#!/usr/bin/env python3
"""
opencode wrapper:
- Default / --openrouter: launch OpenCode routed to OpenRouter (or a local
  OpenAI-compatible endpoint when HARNESS_OPENROUTER_BASE_URL points at one).
- --go: launch OpenCode on an OpenCode Go model, using your normal OpenCode
  login (/connect -> OpenCode) or OPENCODE_API_KEY.
- --profile NAME picks a model from profiles.json; --list-profiles shows them.
- Native management subcommands pass through unchanged.

On OpenRouter cloud the wrapper only chooses the model and lets OpenCode's
built-in OpenRouter provider do the rest, which keeps reasoning and the real
context limits. A custom provider is written only for non-OpenRouter
endpoints, and its API key is referenced as {env:...}, never inlined.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

from open_harness_common import (
    default_profile,
    format_profiles,
    get_profile,
    openrouter_target,
    resolve_harness_model,
    run_interactive,
    selected_profile_name,
)

NATIVE_OVERRIDE_ENV = "OPENCODE_NATIVE_CLI"
BIN_PATH_ENV = "OPENCODE_BIN_PATH"
RECURSION_GUARD_ENV = "HARNESS_OPENCODE_WRAPPER_ACTIVE"
CONFIG_SCHEMA_ENV = "HARNESS_OPENCODE_CONFIG_SCHEMA"  # "v2" (default) or "v1" for pre-2.0 OpenCode
CONTEXT_ENV = "HARNESS_OPENCODE_CONTEXT"
OUTPUT_ENV = "HARNESS_OPENCODE_OUTPUT"
CUSTOM_PROVIDER_ID = "harness"
GO_PROVIDER_ID = "opencode-go"
DEFAULT_CUSTOM_CONTEXT = 131072
DEFAULT_CUSTOM_OUTPUT = 16384


def _wrapper_script_path() -> Path:
    return Path(__file__).resolve()


def _wrapper_cmd_path() -> Path:
    return _wrapper_script_path().with_suffix(".cmd")


def _looks_like_wrapper_shim(path: Path) -> bool:
    if not path.exists():
        return False
    if path.suffix.lower() not in {".cmd", ".bat", ".ps1", ".py"}:
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
    except Exception:
        return False
    return "opencodeopen.py" in text and "python" in text


def _assert_not_wrapper_target(path_like: str | Path) -> None:
    candidate = Path(path_like).resolve()
    if candidate == _wrapper_script_path() or candidate == _wrapper_cmd_path() or _looks_like_wrapper_shim(candidate):
        raise RuntimeError(
            "Resolved native opencode CLI points to this wrapper shim, which would recurse. "
            f"Set {NATIVE_OVERRIDE_ENV} to the native CLI (for example %APPDATA%/npm/opencode.cmd)."
        )


def _native_opencode() -> str:
    override = os.environ.get(NATIVE_OVERRIDE_ENV, "").strip()
    if override:
        override_path = Path(override)
        if not override_path.is_absolute():
            raise RuntimeError(f"{NATIVE_OVERRIDE_ENV} must be an absolute path. Got: {override!r}")
        if not override_path.exists():
            raise RuntimeError(f"{NATIVE_OVERRIDE_ENV} path does not exist: {override}")
        _assert_not_wrapper_target(override_path)
        return str(override_path)

    appdata = os.environ.get("APPDATA", "")
    if appdata:
        candidate = Path(appdata) / "npm" / "opencode.cmd"
        if candidate.exists():
            _assert_not_wrapper_target(candidate)
            return str(candidate)

    path_hit = shutil.which("opencode")
    if path_hit:
        _assert_not_wrapper_target(path_hit)
        return path_hit

    raise RuntimeError(
        "Could not resolve native opencode CLI. "
        f"Install npm opencode or set {NATIVE_OVERRIDE_ENV} to an absolute native CLI path."
    )


def _native_opencode_bin() -> str:
    override = os.environ.get(BIN_PATH_ENV, "").strip()
    if override:
        override_path = Path(override)
        if override_path.is_absolute() and override_path.exists():
            return str(override_path)

    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return ""

    package_root = Path(appdata) / "npm" / "node_modules" / "opencode-ai" / "node_modules"
    candidates = [
        package_root / "opencode-windows-x64" / "bin" / "opencode.exe",
        package_root / "opencode-windows-x64-baseline" / "bin" / "opencode.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return ""


def _delegate_native(argv: list[str]) -> int:
    try:
        native = _native_opencode()
    except Exception as exc:
        print(f"[opencode] {exc}", file=sys.stderr)
        return 1
    env = os.environ.copy()
    env[RECURSION_GUARD_ENV] = "1"
    cmd = [native, *argv]
    return run_interactive(cmd, env)


def _with_psycho_permissions(passthrough: list[str]) -> list[str]:
    flag = "--dangerously-skip-permissions"
    return [item for item in passthrough if item != flag] + [flag]


def _is_openrouter_cloud(base_url: str) -> bool:
    return "openrouter.ai" in base_url.lower()


def _opencode_model_arg(model: str) -> str:
    """OpenRouter cloud model reference: openrouter/<vendor>/<model>."""
    if model.startswith("openrouter/"):
        return model
    return f"openrouter/{model}"


def _custom_model_arg(model: str) -> str:
    bare = model.removeprefix("openrouter/")
    return f"{CUSTOM_PROVIDER_ID}/{bare}"


def _go_model_arg(model: str) -> str:
    if model.startswith(f"{GO_PROVIDER_ID}/"):
        return model
    return f"{GO_PROVIDER_ID}/{model}"


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a whole number of tokens. Got: {raw!r}") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be positive. Got: {raw!r}")
    return value


def _native_openrouter_config_content(model_arg: str) -> str:
    """OpenRouter cloud: pick the model, leave the provider to OpenCode's built-in package."""
    config = {
        "$schema": "https://opencode.ai/config.json",
        "model": model_arg,
    }
    return json.dumps(config, separators=(",", ":"))


def _custom_endpoint_config_content(base_url: str, model: str, key_env: str, schema: str = "v2") -> str:
    """
    Non-OpenRouter OpenAI-compatible endpoint (for example a local GPU server).
    The key is referenced with {env:...} so it never lands in the config string.
    """
    bare = model.removeprefix("openrouter/")
    model_arg = _custom_model_arg(model)
    context = _int_env(CONTEXT_ENV, DEFAULT_CUSTOM_CONTEXT)
    output = _int_env(OUTPUT_ENV, DEFAULT_CUSTOM_OUTPUT)
    key_ref = "{env:" + key_env + "}"

    if schema == "v1":
        provider_block = {
            "provider": {
                CUSTOM_PROVIDER_ID: {
                    "name": "Harness endpoint",
                    "npm": "@ai-sdk/openai-compatible",
                    "options": {"baseURL": base_url, "apiKey": key_ref},
                    "models": {
                        bare: {
                            "name": bare,
                            "reasoning": True,
                            "tool_call": True,
                            "temperature": True,
                            "limit": {"context": context, "output": output},
                        }
                    },
                }
            }
        }
    else:
        provider_block = {
            "providers": {
                CUSTOM_PROVIDER_ID: {
                    "name": "Harness endpoint",
                    "package": "@opencode/ai/providers/openai-compatible",
                    "env": [key_env],
                    "settings": {"baseURL": base_url, "apiKey": key_ref},
                    "models": {
                        bare: {
                            "name": bare,
                            "limit": {"context": context, "output": output},
                        }
                    },
                }
            }
        }

    config = {"$schema": "https://opencode.ai/config.json", "model": model_arg, **provider_block}
    return json.dumps(config, separators=(",", ":"))


def _ensure_isolated_xdg_dirs() -> tuple[str, str, str, str]:
    root = Path.home() / ".opencode-openrouter"
    data_home = root / "data"
    config_home = root / "config"
    cache_home = root / "cache"
    state_home = root / "state"
    for p in (data_home, config_home, cache_home, state_home):
        p.mkdir(parents=True, exist_ok=True)
    return (str(data_home), str(config_home), str(cache_home), str(state_home))


def _resolve_go_model(requested_model: str, profile: str) -> str:
    if requested_model.strip():
        return _go_model_arg(requested_model.strip())
    name = selected_profile_name(profile)
    if not name:
        prof = default_profile()
        if prof is None:
            raise RuntimeError("No --model or --profile given and profiles.json has no default profile.")
    else:
        prof = get_profile(name)
    if not prof.opencode_go:
        raise RuntimeError(f"Profile '{prof.name}' has no opencode_go model. Pick another profile or pass --model.")
    return _go_model_arg(prof.opencode_go)


NATIVE_PASSTHROUGH = {
    "acp",
    "agent",
    "attach",
    "completion",
    "db",
    "debug",
    "export",
    "github",
    "import",
    "mcp",
    "models",
    "plugin",
    "plugins",
    "pr",
    "providers",
    "auth",
    "serve",
    "session",
    "stats",
    "uninstall",
    "upgrade",
    "web",
    "--help",
    "-h",
    "--version",
    "-v",
}


def main() -> int:
    if os.environ.get(RECURSION_GUARD_ENV, "").strip() == "1":
        print(
            "[opencode] recursion guard triggered: wrapper was invoked from inside itself. "
            f"Set {NATIVE_OVERRIDE_ENV} to the native CLI or fix PATH resolution.",
            file=sys.stderr,
        )
        return 2

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--openrouter", action="store_true")
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--model", default="")
    parser.add_argument("--profile", default="")
    parser.add_argument("--list-profiles", action="store_true")
    parser.add_argument("--psycho", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args, passthrough = parser.parse_known_args()

    if args.list_profiles:
        print(format_profiles())
        return 0

    if args.go and args.openrouter:
        print("[opencode] choose one of --go or --openrouter, not both.", file=sys.stderr)
        return 1

    if not args.go and not args.openrouter and not args.psycho:
        if passthrough and passthrough[0] in NATIVE_PASSTHROUGH:
            return _delegate_native(sys.argv[1:])

    try:
        native_cli = _native_opencode()
    except Exception as exc:
        print(f"[opencode] {exc}", file=sys.stderr)
        return 1

    if args.psycho:
        passthrough = _with_psycho_permissions(passthrough)

    env = os.environ.copy()
    env[RECURSION_GUARD_ENV] = "1"
    native_bin = _native_opencode_bin()
    if native_bin:
        env[BIN_PATH_ENV] = native_bin

    if args.go:
        try:
            model_arg = _resolve_go_model(args.model, args.profile)
        except Exception as exc:
            print(f"[opencode] {exc}", file=sys.stderr)
            return 1
        mode = "opencode-go (your normal OpenCode login or OPENCODE_API_KEY)"
        xdg_note = "not isolated (uses your normal OpenCode config and login)"
    else:
        try:
            target = openrouter_target()
            model = resolve_harness_model(args.model, target=target, profile=args.profile)
            schema = (os.environ.get(CONFIG_SCHEMA_ENV, "").strip().lower() or "v2")
            if schema not in {"v1", "v2"}:
                raise RuntimeError(f"{CONFIG_SCHEMA_ENV} must be v1 or v2. Got: {schema!r}")
            if _is_openrouter_cloud(target.base_url):
                model_arg = _opencode_model_arg(model)
                config_content = _native_openrouter_config_content(model_arg)
                mode = "openrouter (native provider)"
            else:
                model_arg = _custom_model_arg(model)
                config_content = _custom_endpoint_config_content(
                    target.base_url, model, target.env_key_name, schema=schema
                )
                mode = f"custom endpoint (schema {schema})"
        except Exception as exc:
            print(f"[opencode] {exc}", file=sys.stderr)
            return 1

        xdg_data_home, xdg_config_home, xdg_cache_home, xdg_state_home = _ensure_isolated_xdg_dirs()
        env["XDG_DATA_HOME"] = xdg_data_home
        env["XDG_CONFIG_HOME"] = xdg_config_home
        env["XDG_CACHE_HOME"] = xdg_cache_home
        env["XDG_STATE_HOME"] = xdg_state_home
        env[target.env_key_name] = target.env_key_value
        env["OPENROUTER_API_KEY"] = target.env_key_value
        env["OPENCODE_CONFIG_CONTENT"] = config_content
        env.pop("OPENAI_BASE_URL", None)
        xdg_note = str(Path.home() / ".opencode-openrouter")
        print(f"[opencode] base_url={target.base_url}", file=sys.stderr)

    env["OPENCODE_MODEL"] = model_arg
    cmd = [native_cli, "-m", model_arg, *passthrough]

    print(f"[opencode] mode={mode} model={model_arg}", file=sys.stderr)
    print(f"[opencode] xdg={xdg_note}", file=sys.stderr)
    print(f"[opencode] native_cli={native_cli}", file=sys.stderr)
    if native_bin:
        print(f"[opencode] native_bin={native_bin}", file=sys.stderr)
    if args.psycho:
        print("[opencode] psycho=--dangerously-skip-permissions", file=sys.stderr)
    print(f"[opencode] cmd={' '.join(shlex.quote(c) for c in cmd)}", file=sys.stderr)

    if args.dry_run:
        return 0

    return run_interactive(cmd, env)


if __name__ == "__main__":
    raise SystemExit(main())
