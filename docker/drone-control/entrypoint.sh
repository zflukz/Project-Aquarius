#!/usr/bin/env bash
# drone-control entrypoint
#   AUTO_RUN   command run once at container start, e.g. "python3 mcpp_mission.py"
#              (empty = nothing; the container just idles as a control station)
#   CONTROL_API=1  also start control_api.py (web interface -> search mission + feedback log)
#                  on CONTROL_API_BIND:CONTROL_API_PORT (compose: 0.0.0.0:8086, not published)
# The script waits for PX4 itself (connect timeout), so no start delay is needed.
source /opt/ros/jazzy/setup.bash

if [ "${CONTROL_API:-0}" = 1 ]; then
    python3 -u /drone-control/control_api.py &
fi

if [ -n "$AUTO_RUN" ]; then
    echo "AUTO_RUN: $AUTO_RUN"
    bash -c "$AUTO_RUN" || echo "AUTO_RUN failed (exit $?)"
fi

exec "$@"
