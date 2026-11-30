#!/usr/bin/env python3
"""
====================================================================================================
SWARM COVERAGE MISSION CONTROLLER (FOR PX4 SITL / GAZEBO)
====================================================================================================
Autonomous Multi-UAV Search & Rescue (SAR) mission planner and executor.
Uses:
- Time-Balanced Centroidal Voronoi Partitioning (Lloyd's Relaxation)
- Dense Boustrophedon Trajectory Planning with Turn Minimization
- Dynamic Fault-Tolerant Replanning with Coverage Memory Grid

Usage:
  # 1. Dry run test (calculate paths and print metrics):
  python3 swarm_mission.py --dry-run

  # 2. Plot 2D visual plan (saves or displays Voronoi cells & paths):
  python3 swarm_mission.py --plot

  # 3. Execute live mission with PX4 SITL in Gazebo:
  python3 swarm_mission.py --run --drones 3 --host localhost
====================================================================================================
"""

import argparse
import asyncio
import math
import sys
import time
from typing import List, Tuple, Dict, Any, Optional

from shapely.geometry import Polygon

from algorithms.voronoi import (
    compute_balanced_seeds,
    compute_bounded_voronoi,
    polygon_to_coords,
)
from algorithms.boustrophedon import generate_boustrophedon_path
from algorithms.coverage_grid import CoverageMemoryGrid

# Default Search & Rescue (SAR) geofence (meters, relative to launch origin)
DEFAULT_SAR_GEOFENCE = [
    [20.0, -75.0],
    [170.0, -75.0],
    [170.0, 75.0],
    [20.0, 75.0]
]

class SwarmPlanner:
    """Calculates coverage partitions, paths, and altitude-deconflicted trajectories."""

    def __init__(
        self,
        num_drones: int = 3,
        geofence: Optional[List[List[float]]] = None,
        sweep_step: float = 20.0,
        base_altitude: float = 10.0,
        transit_alt_step: float = 2.0
    ):
        self.num_drones = num_drones
        self.geofence = geofence or DEFAULT_SAR_GEOFENCE
        self.sweep_step = sweep_step
        self.base_altitude = base_altitude
        self.transit_alt_step = transit_alt_step
        self.coverage_memory = CoverageMemoryGrid(
            boundary_polygon=self.geofence,
            resolution_meters=5.0
        )

    def plan(self) -> List[Dict[str, Any]]:
        """Computes Voronoi partitions and Boustrophedon waypoints for each drone."""
        seeds = compute_balanced_seeds(n=self.num_drones, boundary_polygon=self.geofence)
        cells = compute_bounded_voronoi(seeds, boundary_polygon=self.geofence)

        missions = []
        for i, cell in enumerate(cells):
            uav_id = i + 1
            # Deconflict transit altitude to prevent in-flight mid-air collisions
            transit_alt = self.base_altitude + (i * self.transit_alt_step)
            sweep_alt = self.base_altitude

            path_data = generate_boustrophedon_path(cell, step=self.sweep_step)
            raw_wps = path_data["waypoints"]

            # Convert 2D waypoints [x, y] to 3D NED [x, y, -z] for PX4
            ned_waypoints = []
            for wp in raw_wps:
                ned_waypoints.append({
                    "north_m": float(wp[0]),
                    "east_m": float(wp[1]),
                    "down_m": -float(sweep_alt)
                })

            missions.append({
                "uav_id": uav_id,
                "cell_polygon": polygon_to_coords(cell),
                "cell_area_m2": round(float(cell.area), 2),
                "transit_altitude_m": transit_alt,
                "sweep_altitude_m": sweep_alt,
                "waypoints": ned_waypoints,
                "total_length_m": round(float(path_data.get("total_length", 0.0)), 2),
                "swath_count": path_data.get("swath_count", 0)
            })

        return missions

    def replan_after_failure(
        self,
        failed_uav_id: int,
        active_uav_ids: List[int],
        uncovered_polygon: Optional[Polygon] = None
    ) -> List[Dict[str, Any]]:
        """Dynamically re-partitions remaining uncovered domain among surviving drones."""
        n_survivors = len(active_uav_ids)
        if n_survivors == 0:
            return []

        poly_coords = polygon_to_coords(uncovered_polygon) if uncovered_polygon else self.geofence
        seeds = compute_balanced_seeds(n=n_survivors, boundary_polygon=poly_coords)
        cells = compute_bounded_voronoi(seeds, boundary_polygon=poly_coords)

        replan_missions = []
        for i, (uav_id, cell) in enumerate(zip(active_uav_ids, cells)):
            transit_alt = self.base_altitude + ((i + 1) * self.transit_alt_step)
            path_data = generate_boustrophedon_path(cell, step=self.sweep_step)
            
            ned_wps = [
                {"north_m": float(p[0]), "east_m": float(p[1]), "down_m": -float(self.base_altitude)}
                for p in path_data["waypoints"]
            ]
            replan_missions.append({
                "uav_id": uav_id,
                "transit_altitude_m": transit_alt,
                "waypoints": ned_wps,
                "cell_area_m2": round(float(cell.area), 2)
            })

        return replan_missions


def plot_plan(missions: List[Dict[str, Any]], geofence: List[List[float]], save_path: str = "swarm_plan.png"):
    """Visualizes the Voronoi sectors and Boustrophedon flight lines."""
    try:
        import matplotlib.pyplot as plt
        from matplotlib.patches import Polygon as MplPolygon
    except ImportError:
        print("[!] matplotlib is required for plotting. Install it with: pip install matplotlib")
        return

    fig, ax = plt.subplots(figsize=(10, 8))
    colors = ["#2563EB", "#16A34A", "#DC2626", "#9333EA", "#D97706"]

    # Draw Geofence boundary
    geo_x = [p[0] for p in geofence] + [geofence[0][0]]
    geo_y = [p[1] for p in geofence] + [geofence[0][1]]
    ax.plot(geo_x, geo_y, "k--", linewidth=2.5, label="SAR Geofence")

    # Plot base station / launch pad
    ax.scatter([0.0], [0.0], color="black", s=150, marker="P", zorder=5, label="Launch Base (0,0)")

    for i, m in enumerate(missions):
        uav_id = m["uav_id"]
        color = colors[(uav_id - 1) % len(colors)]
        
        # Draw partition cell
        cell_coords = m["cell_polygon"]
        poly_patch = MplPolygon(cell_coords, closed=True, alpha=0.15, facecolor=color, edgecolor=color, linewidth=1.5)
        ax.add_patch(poly_patch)

        # Draw path
        wps = m["waypoints"]
        wx = [p["north_m"] for p in wps]
        wy = [p["east_m"] for p in wps]
        ax.plot(wx, wy, color=color, linewidth=1.8, marker="o", markersize=3, label=f"UAV {uav_id} ({m['cell_area_m2']} m²)")

    ax.set_title(f"Multi-UAV Search & Rescue Swarm Coverage Plan ({len(missions)} Drones)", fontsize=14, fontweight="bold")
    ax.set_xlabel("Local North (m) [X]")
    ax.set_ylabel("Local East (m) [Y]")
    ax.grid(True, linestyle=":", alpha=0.6)
    ax.legend(loc="upper right")
    ax.axis("equal")

    plt.tight_layout()
    plt.savefig(save_path, dpi=200)
    print(f"[+] Saved plan visualization to: {save_path}")
    try:
        plt.show()
    except Exception:
        pass


async def run_single_uav_mission(uav_id: int, host: str, port: int, mission_data: Dict[str, Any]):
    """Async execution worker for a single UAV using MAVSDK."""
    try:
        from mavsdk import System
        from mavsdk.offboard import PositionNedYaw, OffboardError
    except ImportError:
        print("[!] MAVSDK is not installed. Run: pip install mavsdk")
        return

    drone = System()
    address = f"udp://{host}:{port}"
    print(f"[UAV {uav_id}] Connecting via {address}...")
    await drone.connect(system_address=address)

    async for state in drone.core.connection_state():
        if state.is_connected:
            print(f"[UAV {uav_id}] Connected to PX4 SITL successfully!")
            break

    # 1. Arm and Takeoff
    print(f"[UAV {uav_id}] Arming and Taking off...")
    await drone.action.arm()
    await drone.action.takeoff()
    await asyncio.sleep(6)

    # 2. Enter Offboard mode at transit altitude
    transit_alt = mission_data["transit_altitude_m"]
    await drone.offboard.set_position_ned(PositionNedYaw(0.0, 0.0, -transit_alt, 0.0))
    try:
        await drone.offboard.start()
        print(f"[UAV {uav_id}] Entered Offboard mode at {transit_alt}m altitude.")
    except OffboardError as e:
        print(f"[UAV {uav_id}] Offboard failed: {e}")
        return

    # 3. Follow Boustrophedon Waypoints
    waypoints = mission_data["waypoints"]
    for idx, wp in enumerate(waypoints):
        print(f"[UAV {uav_id}] Waypoint {idx+1}/{len(waypoints)} -> N:{wp['north_m']:.1f} E:{wp['east_m']:.1f} Alt:{-wp['down_m']:.1f}m")
        await drone.offboard.set_position_ned(
            PositionNedYaw(wp["north_m"], wp["east_m"], wp["down_m"], 0.0)
        )
        await asyncio.sleep(2.0)  # In real implementation, check distance threshold

    # 4. RTL and Land
    print(f"[UAV {uav_id}] Coverage completed. Returning to Launch...")
    await drone.offboard.set_position_ned(PositionNedYaw(0.0, 0.0, -transit_alt, 0.0))
    await asyncio.sleep(5)
    await drone.action.land()
    print(f"[UAV {uav_id}] Landed.")


def main():
    parser = argparse.ArgumentParser(description="Multi-UAV Swarm Coverage Mission Controller")
    parser.add_argument("--drones", type=int, default=3, help="Number of UAVs in swarm")
    parser.add_argument("--step", type=float, default=20.0, help="Boustrophedon sweep lane spacing (m)")
    parser.add_argument("--host", type=str, default="localhost", help="PX4 SITL host (e.g. localhost or 10.35.109.73)")
    parser.add_argument("--base-port", type=int, default=14540, help="Starting MAVLink UDP port")
    parser.add_argument("--dry-run", action="store_true", help="Print planning metrics without executing flight")
    parser.add_argument("--plot", action="store_true", help="Plot 2D plan to file and screen")
    parser.add_argument("--run", action="store_true", help="Execute mission via MAVSDK")
    args = parser.parse_args()

    planner = SwarmPlanner(num_drones=args.drones, sweep_step=args.step)
    missions = planner.plan()

    print("=" * 60)
    print(f"  SWARM COVERAGE MISSION PLAN ({args.drones} UAVs)")
    print("=" * 60)
    for m in missions:
        print(f"  [UAV {m['uav_id']}] Area: {m['cell_area_m2']} m² | Transit Alt: {m['transit_altitude_m']}m | "
              f"Waypoints: {len(m['waypoints'])} | Path Length: {m['total_length_m']}m")
    print("=" * 60)

    if args.plot:
        plot_plan(missions, planner.geofence)

    if args.run:
        print(f"[+] Starting async flight execution for {args.drones} drones...")
        tasks = []
        for i, m in enumerate(missions):
            port = args.base_port + i
            tasks.append(run_single_uav_mission(m["uav_id"], args.host, port, m))
        asyncio.run(asyncio.gather(*tasks))

if __name__ == "__main__":
    main()
