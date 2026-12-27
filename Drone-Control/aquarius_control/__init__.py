"""
aquarius_control — shared code of the Drone-Control scripts (control computer side).

  geo.py              lat/lon <-> metres (north, east) from home, polygon helpers
  area.py             search area input: web-interface JSON polygon or rectangle around home
  planners/           coverage planners -> one path [(north, east), ...] per drone
      voronoi.py        DEFAULT: balanced Voronoi partition + boustrophedon sweep (algorithms/, branch algo)
      mcpp.py           grid MCPP: balanced region growing + Spanning Tree Coverage (flight-tested 2026-11)
  link.py             MAVSDK (mavsdk_grpc) connection per drone, clean exit (no leftover mavsdk_server)
  flight.py           PX4 mission upload -> takeoff -> mission -> RTL
  control/            HTTP control API for the web interface (jobs, request handlers, server)

Entry scripts next to this package: coverage_mission.py (search flight), mission_cli.py (goto / status /
rtl / land), control_api.py (web API); mcpp_mission.py is kept as an alias of coverage_mission.py.
Version history + merge notes: Drone-Control/CHANGELOG.md.
"""
__version__ = "2.0.1"
