import { useState } from "react";
import { api, type IngestResult } from "../api";

const SAMPLES: Record<string, string> = {
  json: `[
  {"name": "checkout.latency_ms", "value": 148, "tags": {"service": "api", "region": "us"}},
  {"name": "checkout.latency_ms", "value": 92,  "tags": {"service": "api", "region": "eu"}}
]`,
  statsd: `checkout.latency_ms:148|ms|#service:api,region:us
checkout.count:1|c|#service:api,region:us`,
  logfmt: `level=info service=api latency_ms=148 status=200 msg="checkout ok"
level=error service=api latency_ms=901 status=500 msg="payment declined"`,
};

/**
 * A playground for the ingestion endpoint: paste json / statsd / logfmt, POST
 * it, and see how many events were parsed, accepted, and shed. Exercises the
 * exact same path external producers use.
 */
export function IngestPlayground() {
  const [format, setFormat] = useState<keyof typeof SAMPLES>("json");
  const [body, setBody] = useState(SAMPLES.json);
  const [result, setResult] = useState<(IngestResult & { status: number }) | null>(null);
  const [error, setError] = useState<string | null>(null);

  const send = async () => {
    setError(null);
    try {
      const { status, body: res } = await api.ingest(body, format);
      setResult({ ...res, status });
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const pickFormat = (f: keyof typeof SAMPLES) => {
    setFormat(f);
    setBody(SAMPLES[f]);
    setResult(null);
  };

  return (
    <div className="panel">
      <h2>Ingestion playground</h2>
      <div className="format-tabs">
        {(Object.keys(SAMPLES) as (keyof typeof SAMPLES)[]).map((f) => (
          <button key={f} className={f === format ? "active" : ""} onClick={() => pickFormat(f)}>
            {f}
          </button>
        ))}
      </div>
      <textarea rows={7} value={body} onChange={(e) => setBody(e.target.value)} spellCheck={false} />
      <div className="playground-actions">
        <button className="primary" onClick={send}>POST /api/ingest?format={format}</button>
        {result && (
          <span className={`ingest-result ${result.status === 429 ? "shed" : "ok"}`}>
            parsed {result.parsed} · accepted {result.accepted}
            {result.dropped > 0 ? ` · shed ${result.dropped}` : ""}
            {result.status === 429 ? " (backpressure)" : ""}
          </span>
        )}
        {error && <span className="ingest-result shed">{error}</span>}
      </div>
    </div>
  );
}
