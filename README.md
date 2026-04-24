# cc-buddy-bridge

Approve Claude Code CLI tool calls from an M5StickC Plus running Anthropic's
official `claude-desktop-buddy` firmware.

## What problem it solves

Anthropic's `claude-desktop-buddy` is designed for the Claude **Desktop** app:
the Desktop integration sets a permission hook and forwards tool-call prompts
to the stick over BLE. The same hook path does not wire up cleanly from the
**Claude Code CLI** today, so CLI users with the hardware can't use it.

This bridge fills that gap. A Python `PreToolUse` hook talks to a long-running
bridge process over a UNIX socket; the bridge speaks the buddy BLE protocol to
the stick. Press M5 to allow once, side button to deny — the decision is
surfaced back to Claude Code via `permissionDecision` / `permissionDecisionReason`.

## Hardware requirements

- M5StickC Plus flashed with Anthropic's official `claude-desktop-buddy`
  firmware.
- macOS host with Bluetooth (tested on Darwin 25 / Python 3.12).

## Quick start

1. Flash the stick with the official `claude-desktop-buddy` firmware and pair
   it with your Mac once.
2. Run `uv sync` in this repo.
3. Edit `ADDR` in `bridge.py` to match your stick's BLE address (run
   `uv run probe.py` to discover it).
4. Start the bridge: `uv run bridge.py` — it connects to the stick and listens
   on `/tmp/cc-buddy.sock`.
5. Add this to your project or user `settings.json` so Claude Code invokes
   `hook.py` on each Bash call (adjust the absolute path):

   ```json
   {
     "hooks": {
       "PreToolUse": [
         {
           "matcher": "Bash",
           "hooks": [
             {
               "type": "command",
               "command": "/usr/bin/python3 /absolute/path/to/cc-buddy-bridge/hook.py",
               "timeout": 120
             }
           ]
         }
       ]
     }
   }
   ```

Trigger any Bash tool call in Claude Code. The stick lights up with the
command; M5 approves, side button denies. If the bridge isn't running the hook
fails open and CC falls back to its normal permission flow.

## Known limitations

- `matcher: "Bash"` only — other tools bypass the hook. Widen the matcher in
  `settings.local.json` to cover more.
- `ADDR` is hard-coded; no auto-discovery at bridge start.
- Single in-flight request: concurrent tool calls queue on the bridge.
- macOS BLE only (Bleak on CoreBluetooth). Untested on Linux/Windows.
- Bridge must be launched manually; no launchd plist.

## Credits

All BLE wire protocol, firmware, and hardware design is Anthropic's
`claude-desktop-buddy`. This repo is only the CLI-side glue.
