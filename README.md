# CLI Harness Wrappers

This repository is the source of truth for local harness launcher wrappers.

## Commands

Canonical wrapper commands:

```powershell
C:\Users\keith\dev\cli-harness\codex-os.cmd
C:\Users\keith\dev\cli-harness\claude-os.cmd
C:\Users\keith\dev\cli-harness\opencode.cmd
C:\Users\keith\dev\cli-harness\qwen.cmd
C:\Users\keith\dev\cli-harness\pi.cmd
```

Legacy aliases `codexopen.cmd` and `claudeopen.cmd` are still present for
older scripts, but new usage should prefer `codex-os.cmd` and `claude-os.cmd`.

## Psycho Mode

Every wrapper accepts `--psycho` as a local convenience alias for that harness's
maximum-permission mode:

| Wrapper | Expands to |
| --- | --- |
| `codex-os` | `--dangerously-bypass-approvals-and-sandbox` |
| `claude-os` | `--permission-mode bypassPermissions --dangerously-skip-permissions` |
| `opencode` | `--dangerously-skip-permissions` |
| `qwen` | `--approval-mode yolo` |
| `pi` | nothing: Pi never asks before running tools, so treat every Pi run as psycho |

Examples:

```powershell
codex-os --psycho exec --skip-git-repo-check "Reply with OK"
claude-os --psycho -p "Reply with OK"
opencode --psycho run "Reply with OK"
qwen --psycho --prompt "Reply with OK"
```

## Model Selection

Models are picked by name from `profiles.json`, so a model upgrade is one edit
in one file instead of a change in every wrapper.

```powershell
opencode --list-profiles
opencode --profile kimi run "Plan the refactor"
claude-os --profile glm -p "Review this diff"
pi --profile m4
$env:HARNESS_PROFILE="qwen"   # session-wide pick
```

Precedence, highest first:

1. `--model <full OpenRouter id>`
2. `--profile NAME`, then `HARNESS_PROFILE`
3. `HARNESS_OPENROUTER_MODEL` / `OPENROUTER_MODEL` (process env, then local `.env`)
4. the `default` profile in `profiles.json` (currently `flash`)

The old default, `openai/gpt-oss-120b:free`, is still there as the `free`
profile for smoke tests.

For local GPU endpoints, process-scoped `HARNESS_OPENROUTER_MODEL` can still be
a served model name such as `gpt-oss-120b`.

## OpenCode Go

`opencode --go` and `pi --go` use the OpenCode Go subscription instead of
OpenRouter, with the same profile names (`opencode --go --profile kimi`).
Go uses your normal OpenCode login (`opencode auth login`, or `OPENCODE_API_KEY`
for Pi), so the wrapper does not isolate config for it. DeepSeek models on Go
need the workspace region set to Global in the OpenCode console.

## Pi

`pi.cmd` / `piopen.py` launch [Pi](https://github.com/earendil-works/pi) on
OpenRouter by default (`--go` for OpenCode Go). `--thinking low|medium|high`
passes through. Pi has no approval prompts, so run it in a container or VM for
anything unattended. Override the binary with `PI_NATIVE_CLI`.

## Bench

`bench.py` runs the same tasks through several harness and profile combos on one
of your repos and records pass/fail and time in `bench/results.jsonl`. Each run
gets its own throwaway git worktree, so your checkout is untouched.

```powershell
python bench.py --repo C:\Users\keith\dev\some-repo --tasks bench\tasks.example.json `
  --combo opencode:flash --combo opencode:kimi --combo pi:flash --dry-run
```

Drop `--dry-run` and add `--allow-psycho` to actually run it, inside a
container or VM. Cost is not measured; compare it in OpenRouter's activity page.

## OpenCode Deterministic Launch

During repair and validation, run OpenCode from this repo only:

```powershell
C:\Users\keith\dev\cli-harness\opencode.cmd --psycho run "Reply with OK" --pure
```

Do not use bare `opencode` during repair because shell PATH may resolve a different shim.

## OpenCode Environment Contract

Canonical keys:

- `HARNESS_OPENROUTER_API_KEY`
- `HARNESS_OPENROUTER_BASE_URL`
- `HARNESS_OPENROUTER_MODEL`
- `HARNESS_PROFILE` (optional profile name)
- `HARNESS_PROFILES_FILE` (optional path to another profiles.json)
- `OPENCODE_NATIVE_CLI` (optional absolute path override)
- `HARNESS_OPENCODE_CONFIG_SCHEMA` (`v2` default; `v1` for OpenCode before 2.0, custom endpoints only)
- `HARNESS_OPENCODE_CONTEXT` / `HARNESS_OPENCODE_OUTPUT` (token limits for custom endpoints)

Compatibility keys still supported:

- `OPENROUTER_API_KEY`
- `OPENROUTER_BASE_URL`
- `OPENROUTER_MODEL`

OpenCode wrapper precedence (highest to lowest):

1. Process env `HARNESS_*`
2. Process env `OPENROUTER_*`
3. Local `cli-harness/.env` `HARNESS_*`
4. Local `cli-harness/.env` `OPENROUTER_*`

On OpenRouter cloud the wrapper now uses OpenCode's built-in OpenRouter
provider, which reads `OPENROUTER_API_KEY` itself, and writes only the model
choice into `OPENCODE_CONFIG_CONTENT`. For a custom endpoint (local GPU), the
generated config points at the key with `{env:HARNESS_OPENROUTER_API_KEY}`, so
the key value never appears in the config string or in `--dry-run` output.
Reasoning is no longer switched off.

## Troubleshooting

Check deterministic resolution:

```powershell
python C:\Users\keith\dev\cli-harness\opencodeopen.py --dry-run
```

If PATH points to wrapper recursion, set native CLI explicitly:

```powershell
$env:OPENCODE_NATIVE_CLI="C:\Users\keith\AppData\Roaming\npm\opencode.cmd"
python C:\Users\keith\dev\cli-harness\opencodeopen.py --dry-run
```

If `HARNESS_OPENCODE_WRAPPER_ACTIVE` recursion guard appears, your selected `opencode` executable is a shim that points back to this wrapper.
