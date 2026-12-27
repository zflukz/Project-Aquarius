"""MAVSDK connection per drone (package mavsdk-grpc, `import mavsdk_grpc` — NOT the PyPI `mavsdk`).

PX4 drone i sends to <this computer>:14540+i -> we listen with udpin://0.0.0.0:14540+i; one mavsdk_server
per drone on gRPC port 50051+i. exit_clean() stops every mavsdk_server, otherwise a crashed / timed-out
script keeps udp 14540+i busy and the next one silently hangs.
"""
import asyncio
import os
import sys
import traceback

SYSTEMS = []   # every MAVSDK System, so exit_clean() can stop their mavsdk_server


def address(drone_id):
    return os.environ.get("MAVLINK_URL") or f"udpin://0.0.0.0:{14540 + drone_id}"


def new_system(drone_id):
    from mavsdk_grpc import System
    drone = System(port=50051 + drone_id)
    SYSTEMS.append(drone)
    return drone


async def connect(drone_id, addr, timeout):
    """Connect and wait for global position + home. Returns (drone, home)."""
    drone = new_system(drone_id)
    print(f"[drone{drone_id}] connecting {addr} ...")

    async def ready():
        # inside the timeout: mavsdk_server only answers once it has discovered a vehicle
        await drone.connect(system_address=addr)
        async for state in drone.core.connection_state():
            if state.is_connected:
                break
        async for health in drone.telemetry.health():
            # not is_home_position_ok: MAVSDK can leave it False although HOME_POSITION arrives
            if health.is_global_position_ok:
                break
        async for home in drone.telemetry.home():   # waits for the real home position
            return home

    # not wait_for(): it waits for the cancelled MAVSDK stream to finish, which can block forever
    task = asyncio.ensure_future(ready())
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        task.cancel()
        raise SystemExit(f"[drone{drone_id}] not ready after {timeout:g} s (no connection, global position or home)")
    home = task.result()
    print(f"[drone{drone_id}] connected, home {home.latitude_deg:.6f}, {home.longitude_deg:.6f}")
    return drone, home


async def simple_connect(drone_id, timeout):
    """Connect only (no position / home wait) — for status / rtl / land."""
    drone = new_system(drone_id)

    async def ready():
        # inside the timeout (v1 bug: connect() blocks until a vehicle is discovered -> status hung forever)
        await drone.connect(system_address=address(drone_id))
        async for state in drone.core.connection_state():
            if state.is_connected:
                return
    task = asyncio.ensure_future(ready())
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        task.cancel()
        raise SystemExit(f"drone{drone_id}: no connection after {timeout:g} s ({address(drone_id)})")
    task.result()
    return drone


async def first(stream, timeout=5):
    """First value of a telemetry stream, None after timeout."""
    async def get():
        async for value in stream:
            return value
    try:
        return await asyncio.wait_for(get(), timeout)
    except asyncio.TimeoutError:
        return None


def exit_clean(coro):
    """Run coro, then stop every mavsdk_server and exit. Without this, an error (or SystemExit) leaves
    MAVSDK threads + the mavsdk_server child alive: the script hangs and keeps udp 14540+i busy."""
    code = 0
    # own loop instead of asyncio.run(): its shutdown awaits every cancelled task, and cancelled MAVSDK
    # streams can block that forever (a connect timeout never exited). os._exit below cleans up anyway.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(coro)
    except SystemExit as e:
        if e.code not in (None, 0):
            print(e.code if isinstance(e.code, str) else f"exit {e.code}", file=sys.stderr)
            code = 1
    except KeyboardInterrupt:
        code = 130
    except Exception:
        traceback.print_exc()
        code = 1
    for s in SYSTEMS:
        s._stop_mavsdk_server()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
