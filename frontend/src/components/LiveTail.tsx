import type { Snapshot } from "../types";

/** A live tail of the most recently ingested (parsed + normalised) events. */
export function LiveTail({ snap }: { snap: Snapshot | null }) {
  const tail = snap?.tail ?? [];
  return (
    <div className="panel">
      <h2>Live event tail</h2>
      <div className="tail">
        {tail.map((e, i) => (
          <div key={i} className="tail-row">
            <span className="tail-time">{new Date(e.ts * 1000).toLocaleTimeString()}</span>
            <span className="tail-name">{e.name}</span>
            <span className="tail-val">{e.value}</span>
            <span className="tail-tags">
              {Object.entries(e.tags).map(([k, v]) => (
                <span key={k} className="tag">
                  {k}={v}
                </span>
              ))}
            </span>
          </div>
        ))}
        {tail.length === 0 && <div className="empty">Nothing ingested yet — start the demo or POST some events.</div>}
      </div>
    </div>
  );
}
