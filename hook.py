from __future__ import annotations

import json
import socket
import sys

SOCKET_PATH = "/tmp/cc-buddy.sock"
CONNECT_TIMEOUT = 1.0
READ_TIMEOUT = 115.0

HINT_KEYS = ("command", "file_path", "url", "path", "pattern", "query", "prompt")
HINT_MAX = 200


def make_hint(tool_input) -> str:
    if not isinstance(tool_input, dict):
        return str(tool_input)[:HINT_MAX]
    for key in HINT_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            return val[:HINT_MAX]
    try:
        return json.dumps(tool_input, separators=(",", ":"))[:HINT_MAX]
    except Exception:
        return str(tool_input)[:HINT_MAX]


def fail_open() -> None:
    # exit 0 with no stdout → CC shows the user the permission dialog as usual
    sys.exit(0)


def emit_allow() -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow"},
        }
    }
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    sys.exit(0)


def emit_deny(message: str) -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "deny", "message": message},
        }
    }
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    sys.exit(0)


def ask_bridge(payload: bytes) -> str | None:
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError:
        return None
    try:
        s.settimeout(CONNECT_TIMEOUT)
        s.connect(SOCKET_PATH)
        s.sendall(payload)
        s.settimeout(READ_TIMEOUT)
        buf = bytearray()
        while b"\n" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
    except (FileNotFoundError, ConnectionRefusedError, socket.timeout, OSError):
        return None
    finally:
        try:
            s.close()
        except OSError:
            pass
    line = bytes(buf).split(b"\n", 1)[0].strip()
    if not line:
        return None
    try:
        resp = json.loads(line.decode("utf-8"))
    except Exception:
        return None
    dec = resp.get("decision")
    return dec if isinstance(dec, str) else None


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        fail_open()
        return

    tool_use_id = event.get("tool_use_id") or f"hook_{id(event)}"
    tool_name = event.get("tool_name") or "?"
    tool_input = event.get("tool_input")

    req = {
        "id": str(tool_use_id),
        "tool": str(tool_name),
        "hint": make_hint(tool_input),
    }
    payload = (json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8")

    decision = ask_bridge(payload)

    if decision == "once":
        emit_allow()
    elif decision == "deny":
        emit_deny("denied via Claude Stick")
    else:
        # "timeout", "error", None, or anything unexpected → fall through to
        # CC's normal permission dialog
        fail_open()


if __name__ == "__main__":
    main()
