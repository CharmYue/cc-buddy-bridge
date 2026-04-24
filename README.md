# cc-buddy-bridge

Approve Claude Code CLI tool calls from an M5StickC Plus running Anthropic's
official `claude-desktop-buddy` firmware.

## What problem it solves

Anthropic's official [claude-desktop-buddy](https://github.com/anthropics/claude-desktop-buddy) BLE protocol is exposed by the Claude **Desktop app** only — there's no hook into the Claude Code CLI. If you own the hardware but live in the terminal, the stick can't see your sessions.

This bridge fills that gap: a `PreToolUse` hook talks to a long-running bridge daemon over a UNIX socket, and the bridge speaks the official buddy BLE protocol to the stick. Tool calls in Claude Code CLI light up the stick; you approve (M5 button) or deny (side button) with a physical press. The decision is returned to Claude Code via `permissionDecision` / `permissionDecisionReason`.

## Demo

<p align="center">
  <img src="docs/attention.jpg" width="280" alt="Stick prompting approval for a Bash tool call">
  &nbsp;&nbsp;
  <img src="docs/stats.jpg" width="280" alt="Real usage stats - approved 13, denied 3">
</p>

*Claude Code CLI requests a Bash tool call → stick lights up → press M5 to allow or side button to deny. The decision flows back to the CLI via `permissionDecision`.*

https://github.com/user-attachments/assets/1288c44b-e0c5-4737-b48b-8187b1731c2f

> 📹 End-to-end demo — Claude Code CLI → stick lights up → press M5 to approve → command executes.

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
