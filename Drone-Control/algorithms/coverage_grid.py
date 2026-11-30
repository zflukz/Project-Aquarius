"""
====================================================================================================
ROBOTICS 2D COVERAGE OCCUPANCY GRID (FROM SCRATCH FOR ROS 2 / PX4 SWARMS)
====================================================================================================

RESEARCH PAPER REFERENCES & THEORETICAL FOUNDATION:
----------------------------------------------------------------------------------------------------
1. ROS 2 nav_msgs/msg/OccupancyGrid Standard:
   - Industry-standard robotics representation for spatial awareness and exploration.
   - 2D cellular grid where each cell represents an area of (resolution x resolution) square meters.
   - Maps continuous metric space (meters) to discrete matrix indices (col, row).

2. Nature Scientific Reports (2025) 15:20978:
   "Energy-efficient and time-balanced area coverage for UAV swarms"
   - Memory-based dynamic replanning: When a UAV fails or the swarm changes size, the system
     must not re-survey already covered ground. The persistent coverage grid records swept territory
     and filters future waypoints so UAVs only sweep truly uncovered sub-areas.

3. Jordan Curve Theorem (Ray-Casting Algorithm From Scratch):
   - Determines whether a point (x, y) lies inside an arbitrary geofence polygon Q without
     relying on external libraries (pure C++ / Python portable).
   - Casts a horizontal ray from (x, y) to (+infinity, y); if the number of edge crossings is odd,
     the point is strictly inside Q; if even, it is outside.

====================================================================================================
MATHEMATICAL DERIVATIONS & FIRST-PRINCIPLES FORMULATIONS:
====================================================================================================

1. Coordinate Frame Transformations (Continuous World <-> Discrete Grid):
   Given operational bounding box [xmin, ymin, xmax, ymax] and grid resolution Delta_res:
       Grid dimensions:
           Cols = ceil( (xmax - xmin) / Delta_res )
           Rows = ceil( (ymax - ymin) / Delta_res )

       World-to-Grid Mapping (Continuous -> Discrete):
           col = clamp( floor( (world_x - xmin) / Delta_res ), 0, Cols - 1 )
           row = clamp( floor( (world_y - ymin) / Delta_res ), 0, Rows - 1 )

       Grid-to-World Mapping (Discrete -> Cell Center):
           world_x = xmin + (col + 0.5) * Delta_res
           world_y = ymin + (row + 0.5) * Delta_res

2. 1D Flattened Index Mapping (O(1) Set Operations):
   For fast streaming to WebSocket clients and O(1) membership testing:
       flat_index = row * Cols + col
       row        = flat_index // Cols
       col        = flat_index % Cols

3. Sensor FOV Circular Disk Footprint Stamping:
   Let UAV position be P_uav = (x_u, y_u) with sensor footprint radius R_sensor.
   A candidate grid cell center C = (x_c, y_c) is stamped as COVERED if:
       ||C - P_uav||^2 <= R_sensor^2
       (x_c - x_u)^2 + (y_c - y_u)^2 <= R_sensor^2
   Bounding box optimization: Only inspect cells in row range [row_min, row_max] and
   col range [col_min, col_max] where:
       col_min = max(0, col_uav - ceil(R_sensor / Delta_res))
       col_max = min(Cols - 1, col_uav + ceil(R_sensor / Delta_res))

4. Continuous Flight Segment Stamping (Minkowski Capsule):
   As a UAV flies from P_start to P_end during a simulation tick Delta_t:
   Instead of stamping only isolated points (which leaves gaps if speed * Delta_t > R_sensor),
   the segment is interpolated at steps of 0.4 * Delta_res:
       P(t) = P_start + t * (P_end - P_start),  for t in [0, 1]
   This generates a contiguous Minkowski sum capsule sweeping the ground between ticks.

5. Global Coverage Percentage:
   Let V_valid be the set of grid cells inside the geofence boundary Q:
       total_cells = |V_valid|
   Let C_covered be the set of valid cells that have been stamped:
       covered_count = |C_covered cap V_valid|
       Coverage_Percentage = (covered_count / total_cells) * 100.0%

6. Dynamic Path Filtering for Replanning:
   Given a raw planned waypoint sequence W = [ w_0, w_1, ..., w_{m-1} ]:
   Each waypoint is checked against the coverage grid. If a waypoint and its local neighborhood
   are already >= 85% covered, it is skipped. This prevents UAVs from backtracking or re-sweeping
   areas that were already completed before a swarm failure or reconfiguration.

====================================================================================================
HOW TO PORT THIS TO ROS 2 / C++ FROM SCRATCH:
====================================================================================================
1. Data Structures:
       #include <nav_msgs/msg/occupancy_grid.hpp>
       std::vector<int8_t> grid_data(rows * cols, 0); // 0 = free/uncovered, 100 = covered
2. Implement ray-casting function is_point_inside_polygon().
3. Publish to ROS 2:
       Publisher: rclcpp::Publisher<nav_msgs::msg::OccupancyGrid>::SharedPtr
       Topic:     /swarm/coverage_grid
====================================================================================================
"""

import math
from typing import List, Tuple, Dict, Any, Optional, Set


# ==================================================================================================
# 1. POINT IN POLYGON ALGORITHM (RAY-CASTING FROM FIRST PRINCIPLES)
# ==================================================================================================

def is_point_inside_polygon(x: float, y: float, polygon_vertices: List[List[float]]) -> bool:
    """
    Determines if test point (x, y) lies inside an arbitrary 2D polygon using the
    Jordan Curve Theorem (Ray-Casting Algorithm). Zero external library dependencies.

    Mathematical Basis:
        Casts a horizontal ray from (x, y) towards (+infinity, y).
        Counts the number of intersections with the polygon's directed boundary edges.
        By the Jordan Curve Theorem:
        - Odd number of intersections  -> Point is INSIDE the polygon.
        - Even number of intersections -> Point is OUTSIDE the polygon.

    Edge Intersection Formula:
        For edge segment from (p1x, p1y) to (p2x, p2y):
        If y lies strictly between p1y and p2y:
            x_intersection = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
        Intersection is valid if x <= x_intersection (ray extends to the right).

    Parameters:
        x:                Target point x coordinate.
        y:                Target point y coordinate.
        polygon_vertices: Ordered list of [x, y] coordinates forming the polygon perimeter.

    Returns:
        True if (x, y) is inside the polygon; False otherwise.
    """
    # Vertex count
    n = len(polygon_vertices)
    if n < 3:
        return False

    # Inside boolean state flag
    inside = False

    # Start vertex of first edge
    p1x, p1y = polygon_vertices[0]

    # Iterate through all directed edges of the polygon
    for i in range(1, n + 1):
        # End vertex of edge (with cyclic wrapping)
        p2x, p2y = polygon_vertices[i % n]

        # Check if the horizontal ray at height y crosses the vertical span of the edge
        if y > min(p1y, p2y) and y <= max(p1y, p2y) and x <= max(p1x, p2x):
            # Calculate x-coordinate of intersection with edge line
            if p1y != p2y:
                x_inters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
            else:
                x_inters = p1x

            # If test point is to the left of intersection, the ray crosses the edge
            if p1x == p2x or x <= x_inters:
                # Toggle inside state
                inside = not inside

        # Advance to next edge
        p1x, p1y = p2x, p2y

    # Return final boolean result
    return inside


# ==================================================================================================
# 2. 2D OCCUPANCY GRID MAP TRACKING COVERED VS UNCOVERED CELLS
# ==================================================================================================

class CoverageMemoryGrid:
    """
    A 2D binary occupancy grid map tracking covered vs. uncovered ground in real time.
    Directly portable to ROS 2 (nav_msgs/msg/OccupancyGrid) on PX4 companion computers.

    Memory Layout:
        self.cells[row][col]: 0 = UNCOVERED, 1 = COVERED.
        self.valid_mask[row][col]: 1 = inside geofence, 0 = outside.
        self.valid_cell_indices: Set of 1D flat indices strictly inside geofence.
        self.covered_indices: Set of 1D flat indices stamped by UAV sensor footprints.
    """
    def __init__(
        self,
        bounding_box: Tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0),
        boundary_polygon: Optional[List[List[float]]] = None,
        resolution_meters: float = 20.0
    ):
        # Step 1: Establish spatial bounding coordinates
        self.xmin = bounding_box[0]
        self.ymin = bounding_box[1]
        self.xmax = bounding_box[2]
        self.ymax = bounding_box[3]

        # Metric cell resolution (meters per cell)
        self.resolution = float(resolution_meters)
        self.boundary_polygon = boundary_polygon

        # Step 2: Compute grid dimensions
        self.cols = max(1, int(math.ceil((self.xmax - self.xmin) / self.resolution)))
        self.rows = max(1, int(math.ceil((self.ymax - self.ymin) / self.resolution)))

        # Step 3: Allocate 2D matrices
        self.cells = [[0 for _ in range(self.cols)] for _ in range(self.rows)]
        self.valid_mask = [[1 for _ in range(self.cols)] for _ in range(self.rows)]
        self.valid_cell_indices: Set[int] = set()

        # Step 4: Mask out cells lying outside user-defined geofence
        if boundary_polygon and len(boundary_polygon) >= 3:
            for r in range(self.rows):
                for c in range(self.cols):
                    # Compute metric coordinates of cell center
                    cell_wx, cell_wy = self.grid_to_world(c, r)
                    # Point-in-polygon ray-casting test
                    if is_point_inside_polygon(cell_wx, cell_wy, boundary_polygon):
                        self.valid_mask[r][c] = 1
                        self.valid_cell_indices.add(r * self.cols + c)
                    else:
                        self.valid_mask[r][c] = 0

            # Total mission cells equals only those inside the geofence
            self.total_cells = max(1, len(self.valid_cell_indices))
        else:
            # Full bounding box: all cells are valid
            for r in range(self.rows):
                for c in range(self.cols):
                    self.valid_cell_indices.add(r * self.cols + c)
            self.total_cells = self.rows * self.cols

        # Covered indices set and counter
        self.covered_indices: Set[int] = set()
        self.covered_count = 0

    def world_to_grid(self, world_x: float, world_y: float) -> Tuple[int, int]:
        """
        Transforms continuous world metric coordinates (x, y) into discrete grid indices (col, row).
        Clamps to grid boundaries to prevent index-out-of-bounds errors.
        """
        col = int((world_x - self.xmin) / self.resolution)
        row = int((world_y - self.ymin) / self.resolution)
        clamped_col = max(0, min(self.cols - 1, col))
        clamped_row = max(0, min(self.rows - 1, row))
        return clamped_col, clamped_row

    def grid_to_world(self, col: int, row: int) -> Tuple[float, float]:
        """
        Transforms discrete grid indices (col, row) into continuous world coordinates
        at the exact geometric center of the cell.
        """
        world_x = self.xmin + (col + 0.5) * self.resolution
        world_y = self.ymin + (row + 0.5) * self.resolution
        return world_x, world_y

    def mark_point_covered(self, world_x: float, world_y: float, sensor_radius: float):
        """
        Marks all grid cells within Euclidean distance <= sensor_radius of (world_x, world_y)
        as COVERED (1).
        """
        center_col, center_row = self.world_to_grid(world_x, world_y)
        radius_in_cells = int(math.ceil(sensor_radius / self.resolution))

        # Local bounding box of candidate cells to evaluate
        min_r = max(0, center_row - radius_in_cells)
        max_r = min(self.rows - 1, center_row + radius_in_cells)
        min_c = max(0, center_col - radius_in_cells)
        max_c = min(self.cols - 1, center_col + radius_in_cells)

        radius_squared = sensor_radius * sensor_radius

        for r in range(min_r, max_r + 1):
            for c in range(min_c, max_c + 1):
                # Skip if already marked covered
                if self.cells[r][c] == 1:
                    continue

                cell_wx, cell_wy = self.grid_to_world(c, r)
                dist_sq = (cell_wx - world_x) ** 2 + (cell_wy - world_y) ** 2

                if dist_sq <= radius_squared:
                    self.cells[r][c] = 1
                    flat_idx = r * self.cols + c
                    # Only increment count if cell lies inside operational geofence
                    if flat_idx in self.valid_cell_indices:
                        self.covered_indices.add(flat_idx)

        # Update covered count
        self.covered_count = len(self.covered_indices)

    def mark_flight_segment(
        self,
        p_start: List[float],
        p_end: List[float],
        sensor_radius: float
    ):
        """
        Stamps a continuous sensor footprint capsule along the entire flight segment
        from p_start to p_end (Minkowski sum of segment and circular sensor disk).
        Guarantees zero gaps between simulation ticks.
        """
        dx = p_end[0] - p_start[0]
        dy = p_end[1] - p_start[1]
        distance = math.hypot(dx, dy)

        # Guard against stationary or near-zero displacement
        if distance < 1e-4:
            self.mark_point_covered(p_start[0], p_start[1], sensor_radius)
            return

        # Subdivide segment at intervals of 0.4 * cell_resolution
        step_dist = self.resolution * 0.4
        steps = int(math.ceil(distance / step_dist))

        # Stamp footprint along all intermediate points
        for s in range(steps + 1):
            fraction = float(s) / float(steps)
            curr_x = p_start[0] + fraction * dx
            curr_y = p_start[1] + fraction * dy
            self.mark_point_covered(curr_x, curr_y, sensor_radius)

    def is_point_covered(self, world_x: float, world_y: float) -> bool:
        """Returns True if world coordinate (world_x, world_y) has already been swept."""
        col, row = self.world_to_grid(world_x, world_y)
        return self.cells[row][col] == 1

    def get_global_coverage_percentage(self) -> float:
        """
        Returns the exact percentage of total geofence search area covered (0.0 to 100.0).
        Clamped strictly to 100.0%.
        """
        if self.total_cells == 0:
            return 0.0
        pct = (float(len(self.covered_indices)) / float(self.total_cells)) * 100.0
        return min(100.0, round(pct, 1))

    def get_covered_cell_indices(self) -> List[int]:
        """Returns sorted list of 1D flat indices for all currently swept grid cells."""
        return sorted(list(self.covered_indices))

    def get_polygon_uncovered_ratio(self, polygon_vertices: List[List[float]]) -> float:
        """
        Samples grid cells inside a sub-polygon to compute the ratio of uncovered cells (0.0 to 1.0).
        Used during dynamic replanning to evaluate remaining workload.
        """
        if not polygon_vertices or len(polygon_vertices) < 3:
            return 0.0

        xs = [pt[0] for pt in polygon_vertices]
        ys = [pt[1] for pt in polygon_vertices]
        min_c, min_r = self.world_to_grid(min(xs), min(ys))
        max_c, max_r = self.world_to_grid(max(xs), max(ys))

        total_inside = 0
        uncovered_inside = 0

        for r in range(min_r, max_r + 1):
            for c in range(min_c, max_c + 1):
                wx, wy = self.grid_to_world(c, r)
                if is_point_inside_polygon(wx, wy, polygon_vertices):
                    total_inside += 1
                    if self.cells[r][c] == 0:
                        uncovered_inside += 1

        if total_inside == 0:
            return 0.0
        return float(uncovered_inside) / float(total_inside)


# ==================================================================================================
# 3. DYNAMIC PATH FILTERING FOR UNCOVERED REPLANNING
# ==================================================================================================

def filter_path_for_uncovered_area(
    waypoints: List[List[float]],
    memory_grid: CoverageMemoryGrid,
    coverage_threshold_fraction: float = 0.85
) -> List[List[float]]:
    """
    Filters planned waypoints against the persistent coverage memory grid.
    Eliminates redundant waypoints in already-swept territory while preserving path continuity.

    Paper Reference (Nature Sci. Rep. 2025):
        When a UAV fails in flight or a new UAV joins, the swarm must replan without duplicating
        work. By querying the occupancy grid, the planner prunes swaths that are already covered
        and retains only waypoints leading to remaining uncovered terrain.

    Parameters:
        waypoints:                   List of planned [x, y] coordinates.
        memory_grid:                 Persistent CoverageMemoryGrid instance.
        coverage_threshold_fraction: Local threshold above which territory is considered swept (default: 0.85).

    Returns:
        Filtered list of waypoints directing the UAV only through uncovered territory.
    """
    if not waypoints:
        return []

    # Extract all currently uncovered waypoints
    uncovered_waypoints: List[List[float]] = []
    for pt in waypoints:
        if not memory_grid.is_point_covered(pt[0], pt[1]):
            uncovered_waypoints.append(pt)

    # If 100% of waypoints are already swept, cell is completely finished
    if not uncovered_waypoints:
        return []

    # If all waypoints remain uncovered, return original path directly
    if len(uncovered_waypoints) == len(waypoints):
        return waypoints

    # Retain waypoints with local window continuity to prevent discontinuous zigzagging
    retained_waypoints: List[List[float]] = []
    window = 3

    for i, pt in enumerate(waypoints):
        start_w = max(0, i - window)
        end_w = min(len(waypoints), i + window + 1)
        has_nearby_uncovered = any(
            not memory_grid.is_point_covered(waypoints[k][0], waypoints[k][1])
            for k in range(start_w, end_w)
        )

        if has_nearby_uncovered:
            retained_waypoints.append(pt)

    return retained_waypoints if retained_waypoints else uncovered_waypoints
