# Bridges Claude Code CLI's PreToolUse hook to the claude-desktop-buddy M5Stick
# over BLE. Hook connects via UNIX socket → bridge forwards to stick as a
# snapshot → user presses a button → stick emits a permission decision → bridge
# returns the decision to the hook, which translates it into the CC permission
# protocol. One in-flight permission at a time (serialized by permission_lock).

import asyncio
import json
import os
import signal
import time
from dataclasses import dataclass
from typing import Optional

from bleak import BleakClient

# BLE target: Anthropic's official claude-desktop-buddy firmware on an M5StickC
# Plus. Exposes a Nordic UART Service (NUS); RX = writes from host to stick,
# TX = notifications from stick to host. Wire format is newline-delimited JSON.
ADDR = "F79734C6-3551-25DF-24BE-489C7FA6CC45"
RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

SOCKET_PATH = "/tmp/cc-buddy.sock"
HEARTBEAT_INTERVAL = 3.0
# Must stay under the hook's own timeout (120s in settings.local.json) so the
# bridge answers first; otherwise CC kills the hook and we never emit a
# decision — the stick would then approve into a request that's already dead.
PERMISSION_TIMEOUT = 110.0
# After this many consecutive heartbeat failures the BLE link is assumed dead
# (stick out of power / out of range / bluetooth wedged). bleak's BleakClient
# can stay "connected" while every write raises — KeepAlive in launchd only
# helps if the process actually exits, so we self-exit and let launchd respawn.
HEARTBEAT_FAIL_LIMIT = 5


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _tz_offset_seconds() -> int:
    return -time.altzone if time.daylight and time.localtime().tm_isdst else -time.timezone


@dataclass
class PendingRequest:
    id: str
    tool: str
    hint: str
    decision_future: asyncio.Future


class Bridge:
    # State machine: at most one PendingRequest lives at a time.
    #   idle          pending is None, snapshot advertises 0 waiting
    #   waiting       hook arrived → pending set → snapshot pushed → stick UI lit
    #   resolved      stick returned decision, or PERMISSION_TIMEOUT fired
    # permission_lock serializes hook clients so a second Bash call queues
    # behind the first instead of racing for the stick's attention.
    def __init__(self) -> None:
        self.client: Optional[BleakClient] = None
        self.rx_buffer = bytearray()
        self.tx_queue: asyncio.Queue = asyncio.Queue()
        self.pending: Optional[PendingRequest] = None
        self.write_lock = asyncio.Lock()
        self.permission_lock = asyncio.Lock()

    def on_tx(self, _sender, data: bytearray) -> None:
        self.rx_buffer.extend(data)
        while True:
            nl = self.rx_buffer.find(b"\n")
            if nl < 0:
                return
            line = bytes(self.rx_buffer[:nl])
            del self.rx_buffer[: nl + 1]
            if not line.strip():
                continue
            try:
                obj = json.loads(line.decode("utf-8"))
            except Exception as e:
                _log(f"[tx:parse_err] {line!r}: {e}")
                continue
            _log(f"[stick→] {json.dumps(obj, separators=(',', ':'))}")
            self.tx_queue.put_nowait(obj)

    async def send_line(self, obj: dict) -> None:
        assert self.client is not None
        payload = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        async with self.write_lock:
            await self.client.write_gatt_char(RX_UUID, payload, response=True)

    def current_snapshot(self) -> dict:
        if self.pending is not None:
            return {
                "total": 1,
                "running": 0,
                "waiting": 1,
                "msg": f"approve: {self.pending.tool}",
                "entries": [self.pending.hint[:60]] if self.pending.hint else [],
                "tokens": 0,
                "tokens_today": 0,
                "prompt": {
                    "id": self.pending.id,
                    "tool": self.pending.tool,
                    "hint": self.pending.hint,
                },
            }
        return {
            "total": 0,
            "running": 0,
            "waiting": 0,
            "msg": "",
            "entries": [],
            "tokens": 0,
            "tokens_today": 0,
        }

    async def push_snapshot(self) -> None:
        await self.send_line(self.current_snapshot())

    async def heartbeat_loop(self) -> None:
        consecutive_failures = 0
        while True:
            try:
                await self.push_snapshot()
                consecutive_failures = 0
            except Exception as e:
                consecutive_failures += 1
                _log(
                    f"[heartbeat] write failed "
                    f"({consecutive_failures}/{HEARTBEAT_FAIL_LIMIT}): {e}"
                )
                if consecutive_failures >= HEARTBEAT_FAIL_LIMIT:
                    # os._exit bypasses asyncio cleanup, which deadlocks on a
                    # wedged BleakClient — by the time we get here, that client
                    # is already useless.
                    _log("[heartbeat] BLE link dead — exiting for launchd respawn")
                    os._exit(1)
            await asyncio.sleep(HEARTBEAT_INTERVAL)

    async def tx_dispatcher(self) -> None:
        # Stick → host protocol: the only message we expect is
        #   {"cmd":"permission","id":"<tool_use_id>","decision":"once|deny|..."}
        # Firmware waits for an {"ack":"permission"} before clearing its UI,
        # so we ack first and resolve the pending future second. Orphan ids
        # (decision arrived after our timeout) are dropped.
        while True:
            msg = await self.tx_queue.get()
            cmd = msg.get("cmd")
            if cmd == "permission":
                try:
                    await self.send_line({"ack": "permission", "ok": True, "n": 0})
                except Exception as e:
                    _log(f"[tx:ack_err] {e}")
                mid = msg.get("id")
                decision = msg.get("decision")
                if self.pending and self.pending.id == mid:
                    if not self.pending.decision_future.done():
                        self.pending.decision_future.set_result(decision)
                else:
                    _log(f"[tx] orphan permission id={mid!r} decision={decision!r}")

    async def handle_hook_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername") or "?"
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
        except asyncio.TimeoutError:
            _log(f"[sock {peer}] no line within 5s")
            writer.close()
            return
        if not raw:
            writer.close()
            return
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception as e:
            _log(f"[sock {peer}] bad json: {e} raw={raw!r}")
            writer.write(
                (json.dumps({"decision": "error", "error": "bad_json"}) + "\n").encode()
            )
            await writer.drain()
            writer.close()
            return

        rid = str(req.get("id") or f"req_{int(time.time() * 1000)}")
        tool = str(req.get("tool") or "?")
        hint = str(req.get("hint") or "")
        _log(f"[sock] got request id={rid} tool={tool} hint={hint!r}")

        async with self.permission_lock:
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self.pending = PendingRequest(id=rid, tool=tool, hint=hint, decision_future=fut)
            try:
                await self.push_snapshot()
            except Exception as e:
                _log(f"[sock] snapshot push failed: {e}")

            # Race the stick decision against the hook caller's socket.
            # If the hook process exits early (CC's own dialog took the
            # decision, user hit Esc, hook killed) the socket EOFs and we
            # clear the stick immediately instead of leaving it lit until
            # PERMISSION_TIMEOUT.
            decision_task = asyncio.create_task(
                asyncio.wait_for(fut, timeout=PERMISSION_TIMEOUT),
                name=f"decision:{rid}",
            )
            eof_task = asyncio.create_task(reader.read(1), name=f"eof:{rid}")
            done, _pending = await asyncio.wait(
                {decision_task, eof_task},
                return_when=asyncio.FIRST_COMPLETED,
            )

            client_gone = False
            if decision_task in done:
                eof_task.cancel()
                try:
                    decision = decision_task.result()
                except asyncio.TimeoutError:
                    decision = "timeout"
                    _log(f"[sock] id={rid} timed out")
            else:
                # eof_task finished first — hook caller is gone
                client_gone = True
                decision = "abandoned"
                decision_task.cancel()
                _log(f"[sock] id={rid} hook caller went away — clearing stick")

            self.pending = None
            try:
                await self.push_snapshot()
            except Exception as e:
                _log(f"[sock] idle snapshot push failed: {e}")

        _log(f"[sock] id={rid} → decision={decision}")
        if not client_gone:
            try:
                writer.write((json.dumps({"decision": decision}) + "\n").encode("utf-8"))
                await writer.drain()
            except Exception as e:
                _log(f"[sock] write back failed: {e}")
        try:
            writer.close()
        except Exception:
            pass


async def run() -> None:
    bridge = Bridge()

    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)

    stop_event = asyncio.Event()

    def _stop(*_: object) -> None:
        _log("signal received, shutting down")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            pass

    _log(f"connecting to {ADDR}")
    async with BleakClient(ADDR, timeout=15.0) as client:
        bridge.client = client
        _log(f"connected. mtu={client.mtu_size}")
        await client.start_notify(TX_UUID, bridge.on_tx)
        _log("subscribed TX")

        await bridge.send_line({"time": [int(time.time()), _tz_offset_seconds()]})
        await bridge.send_line({"cmd": "owner", "name": "Kylo"})

        server = await asyncio.start_unix_server(
            bridge.handle_hook_client, path=SOCKET_PATH
        )
        os.chmod(SOCKET_PATH, 0o600)
        _log(f"listening on {SOCKET_PATH}")

        hb_task = asyncio.create_task(bridge.heartbeat_loop(), name="heartbeat")
        tx_task = asyncio.create_task(bridge.tx_dispatcher(), name="tx_dispatcher")
        srv_task = asyncio.create_task(server.serve_forever(), name="unix_server")
        stop_task = asyncio.create_task(stop_event.wait(), name="stop_wait")

        done, pending = await asyncio.wait(
            {hb_task, tx_task, srv_task, stop_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()
        for t in done:
            if t is not stop_task and not t.cancelled():
                exc = t.exception()
                if exc:
                    _log(f"task {t.get_name()} raised: {exc!r}")

        server.close()
        try:
            await server.wait_closed()
        except Exception:
            pass
        try:
            await client.stop_notify(TX_UUID)
        except Exception:
            pass

    if os.path.exists(SOCKET_PATH):
        os.unlink(SOCKET_PATH)
    _log("bye")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
