import asyncio
import sys

from bleak import BleakScanner

NUS_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


def _fmt(device, adv) -> str:
    name = adv.local_name or device.name or "(no name)"
    svc_uuids = adv.service_uuids or []
    return f"- {name}  addr={device.address}  rssi={adv.rssi}  services={svc_uuids}"


async def main() -> int:
    print("scanning BLE for 8s...", flush=True)
    discovered = await BleakScanner.discover(timeout=8.0, return_adv=True)

    by_name = [
        (device, adv)
        for device, adv in discovered.values()
        if (adv.local_name or device.name or "").startswith("Claude")
    ]

    if by_name:
        for device, adv in by_name:
            print(_fmt(device, adv))
        print(f"found {len(by_name)} Claude device(s) by name")
        return 0

    print("no name match; falling back to Nordic UART Service UUID filter", flush=True)
    by_uuid = [
        (device, adv)
        for device, adv in discovered.values()
        if any(u.lower() == NUS_UUID for u in (adv.service_uuids or []))
    ]
    for device, adv in by_uuid:
        print(_fmt(device, adv))
    print(f"found {len(by_uuid)} device(s) by NUS UUID")
    return 0 if by_uuid else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
