import { CircleMarker, Polyline, Tooltip } from "react-leaflet";

// Drone i colour (map paths, markers, status list). Red is the search area polygon.
export const COLORS = ["#1e88e5", "#fdd835", "#43a047", "#8e24aa", "#fb8c00", "#00acc1", "#6d4c41", "#d81b60", "#7cb342", "#3949ab"];
export const color = (i) => COLORS[Number(i) % COLORS.length];

// Planned coverage path per drone (from the PLAN lines of coverage_mission.py) + each drone's home.
export default function MapOverlays({ plan, planKind, drones }) {
  return (
    <>
      {plan.map((p) => (
        <Polyline key={`${planKind}-${p.drone}`} positions={p.waypoints} interactive={false}
          pathOptions={{ color: color(p.drone), weight: 3, opacity: planKind === "preview" ? 0.6 : 0.95,
            dashArray: planKind === "preview" ? "6 6" : null }} />
      ))}
      {Object.entries(drones).filter(([, d]) => d.home).map(([i, d]) => (
        <CircleMarker key={i} center={d.home} radius={9} interactive={false}
          pathOptions={{ color: "#fff", weight: 2, fillColor: color(i), fillOpacity: 1 }}>
          <Tooltip permanent direction="center" className="home-label">{i}</Tooltip>
        </CircleMarker>
      ))}
    </>
  );
}
