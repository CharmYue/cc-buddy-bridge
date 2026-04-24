import asyncio
import json
import time

from bleak import BleakClient

ADDR = "F79734C6-3551-25DF-24BE-489C7FA6CC45"
RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

HOLD_SECONDS = 30

rx_buffer = bytearray()


def on_tx(_sender, data: bytearray) -> None:
    rx_buffer.extend(data)
    while True:
        nl = rx_buffer.find(b"\n")
        if nl < 0:
            return
        line = bytes(rx_buffer[:nl])
        del rx_buffer[: nl + 1]
        if not line.strip():
            continue
        try:
            obj = json.loads(line.decode("utf-8"))
            print(f"[stick] {json.dumps(obj)}", flush=True)
        except Exception as e:
            print(f"[stick:raw] {line!r}  (parse err: {e})", flush=True)


async def send_line(client: BleakClient, obj: dict) -> None:
    payload = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
    print(f"[desktop] {payload!r}", flush=True)
    await client.write_gatt_char(RX_UUID, payload, response=True)


async def main() -> int:
    print(f"connecting to {ADDR} ...", flush=True)
    async with BleakClient(ADDR, timeout=15.0) as client:
        print(f"connected. mtu={client.mtu_size}", flush=True)
        await client.start_notify(TX_UUID, on_tx)
        print("subscribed to TX. sending one-shot time+owner, then attention snapshot.", flush=True)

        now = int(time.time())
        tz_off = -time.timezone if time.daylight == 0 else -time.altzone
        await send_line(client, {"time": [now, tz_off]})
        await send_line(client, {"cmd": "owner", "name": "Kylo"})

        snapshot = {
            "total": 1,
            "running": 0,
            "waiting": 1,
            "msg": "approve: Bash",
            "entries": ["10:42 test run"],
            "tokens": 0,
            "tokens_today": 0,
            "prompt": {
                "id": "req_test_001",
                "tool": "Bash",
                "hint": "echo hello",
            },
        }
        await send_line(client, snapshot)

        print(f"holding connection for {HOLD_SECONDS}s, printing incoming TX...", flush=True)
        await asyncio.sleep(HOLD_SECONDS)

        await client.stop_notify(TX_UUID)
        print("disconnecting.", flush=True)
    print("done.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
