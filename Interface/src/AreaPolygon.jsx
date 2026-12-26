import { Fragment } from "react";
import L from "leaflet";
import { Marker, Polygon, Polyline } from "react-leaflet";

const vertexIcon = L.divIcon({ className: "vertex", iconSize: [14, 14] });
const midIcon = L.divIcon({ className: "vertex mid", iconSize: [10, 10] });

// Editable search area: drag a vertex to move it, right-click a vertex to delete it, drag / click a
// midpoint to insert a vertex there. Clicks on the map (also inside the polygon) add a point (App.jsx).
export default function AreaPolygon({ points, onChange }) {
  if (!points.length) return null;
  const pos = points.map((p) => [p.lat, p.lng]);
  const set = (i, ll) => onChange(points.map((p, k) => (k === i ? { lat: ll.lat, lng: ll.lng } : p)));
  const insert = (i, ll) => onChange([...points.slice(0, i + 1), { lat: ll.lat, lng: ll.lng }, ...points.slice(i + 1)]);
  const remove = (i) => onChange(points.filter((_, k) => k !== i));
  const style = { color: "#e53935", weight: 2, fillColor: "#e53935", fillOpacity: 0.2 };

  return (
    <>
      {points.length > 2 ? <Polygon positions={pos} pathOptions={style} /> : <Polyline positions={pos} pathOptions={style} />}
      {points.map((p, i) => {
        const next = points[(i + 1) % points.length];
        const showMid = points.length > 2 || i < points.length - 1;
        const mid = { lat: (p.lat + next.lat) / 2, lng: (p.lng + next.lng) / 2 };
        return (
          <Fragment key={i}>
            <Marker position={p} icon={vertexIcon} draggable
              eventHandlers={{ dragend: (e) => set(i, e.target.getLatLng()), contextmenu: () => remove(i) }} />
            {showMid && points.length > 1 && (
              <Marker position={mid} icon={midIcon} draggable opacity={0.7}
                eventHandlers={{ dragend: (e) => insert(i, e.target.getLatLng()), click: () => insert(i, mid) }} />
            )}
          </Fragment>
        );
      })}
    </>
  );
}
