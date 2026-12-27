"""
mcpp_mission.py — kept for compatibility (aquarius CLI, AUTO_RUN, old docs). Same as coverage_mission.py:
same options, same default planner (voronoi since v2.0.0); `--algo mcpp` / PLANNER=mcpp for the old
grid MCPP. Code moved to aquarius_control/ (2026-12-26, see CHANGELOG.md).
"""
from coverage_mission import main

if __name__ == "__main__":
    main()
