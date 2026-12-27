"""PX4 mission flight: upload lat/lon waypoints as a normal mission (QGroundControl / Grafana see it),
takeoff, fly the mission, explicit RTL, wait for landing. Commands over MAVLink only."""
import asyncio


async def fly(drone_id, drone, waypoints, alt, speed):
    from mavsdk_grpc.mission import MissionItem, MissionPlan
    tag = f"[drone{drone_id}]"
    nan = float("nan")
    items = [MissionItem(lat, lon, alt, speed, True, nan, nan,
                         MissionItem.CameraAction.NONE, nan, nan, 1.0, nan, nan,
                         MissionItem.VehicleAction.NONE)
             for lat, lon in waypoints]

    await drone.mission.clear_mission()
    # must be set before upload: MAVSDK appends the RTL item while uploading
    await drone.mission.set_return_to_launch_after_mission(True)
    await drone.mission.upload_mission(MissionPlan(items))
    print(f"{tag} mission uploaded ({len(items)} waypoints, alt {alt:g} m) — visible in QGroundControl")

    async for in_air in drone.telemetry.in_air():
        break
    if in_air:
        print(f"{tag} already flying, skipping takeoff")
    else:
        await drone.action.set_takeoff_altitude(alt)
        print(f"{tag} arming + takeoff ...")
        await drone.action.arm()
        await drone.action.takeoff()
        # PX4 spools up ~5 s before climbing (see flight_test.py)
        end = asyncio.get_event_loop().time() + 40
        async for pos in drone.telemetry.position():
            if pos.relative_altitude_m > alt * 0.8 or asyncio.get_event_loop().time() > end:
                break

    await drone.mission.start_mission()
    print(f"{tag} mission started")
    async for prog in drone.mission.mission_progress():
        print(f"{tag} waypoint {prog.current}/{prog.total}")
        if prog.total and prog.current == prog.total:
            break

    print(f"{tag} mission done, returning to launch ...")
    await drone.action.return_to_launch()   # explicit too, in case PX4 just loiters
    async for in_air in drone.telemetry.in_air():
        if not in_air:
            break
    print(f"{tag} landed")
