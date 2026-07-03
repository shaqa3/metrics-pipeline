import { useEffect, useRef, useState } from "react";
import type { Snapshot } from "./types";

export interface Live {
  snapshot: Snapshot | null;
  connected: boolean;
  transport: "ws" | "poll";
}

const POLL_MS = 1500;

/**
 * Live dashboard snapshot over the WebSocket (`/api/ws`), with automatic
 * reconnect and a REST-polling fallback so the UI keeps working if the socket
 * can't be established.
 */
export function useLive(): Live {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connected, setConnected] = useState(false);
  const [transport, setTransport] = useState<"ws" | "poll">("ws");
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let closed = false;
    let reconnectTimer: ReturnType<typeof setTimeout>;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    let failures = 0;

    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const pollOnce = async () => {
      try {
        const res = await fetch("/api/stats");
        const data = (await res.json()) as Snapshot;
        setSnapshot({ ...data, type: "snapshot" });
        setConnected(true);
      } catch {
        setConnected(false);
      }
    };

    const startPolling = () => {
      if (pollTimer) return;
      setTransport("poll");
      pollOnce();
      pollTimer = setInterval(pollOnce, POLL_MS);
    };

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/api/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        failures = 0;
        stopPolling();
        setTransport("ws");
        setConnected(true);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data) as Snapshot;
        if (msg.type === "snapshot") setSnapshot(msg);
      };
      ws.onclose = () => {
        setConnected(false);
        wsRef.current = null;
        if (closed) return;
        failures += 1;
        if (failures >= 2) startPolling();
        reconnectTimer = setTimeout(connect, Math.min(1000 * failures, 5000));
      };
      ws.onerror = () => ws.close();
    };

    connect();
    return () => {
      closed = true;
      clearTimeout(reconnectTimer);
      stopPolling();
      wsRef.current?.close();
    };
  }, []);

  return { snapshot, connected, transport };
}
