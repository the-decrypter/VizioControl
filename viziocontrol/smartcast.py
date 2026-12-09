import asyncio
from dataclasses import dataclass

from vizaio import DeviceType, Vizio, VizioAuthError, VizioError


TITLE = "VizioControl"


def television(address, token=None):
    return Vizio(host=address, device_type=DeviceType.TV, auth_token=token, timeout=3)


async def begin_pair(address, device_id):
    async with television(address) as tv:
        return await tv.begin_pair(device_id=device_id, device_name=TITLE)


async def finish_pair(address, device_id, challenge, pin):
    async with television(address) as tv:
        return await tv.finish_pair(device_id=device_id, challenge=challenge, pin=pin)


async def cancel_pair(address, device_id):
    async with television(address) as tv:
        await tv.cancel_pair(device_id=device_id, device_name=TITLE)


@dataclass(frozen=True)
class Status:
    power: bool
    volume: int | None
    muted: bool | None
    active_input: str | None


async def optional(request):
    try:
        return await request
    except VizioAuthError:
        raise
    except VizioError:
        return None


async def state(tv):
    power = await tv.get_power_state()
    if not power:
        return Status(False, None, None, None)
    results = await asyncio.gather(
        optional(tv.get_volume()), optional(tv.is_muted()), optional(tv.get_current_input())
    )
    return Status(power, *results)


async def device_info(tv):
    results = await asyncio.gather(optional(tv.get_model_name()), optional(tv.get_version()))
    return tuple(value or "Unavailable" for value in results)


async def select_input(tv, item):
    name = item.cname or item.name
    await tv.set_input(name)
    for _ in range(12):
        await asyncio.sleep(0.5)
        if any(i.is_current and (i.cname or i.name) == name for i in await tv.get_inputs()):
            return True
    return False
