"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { wsUrl } from "@/lib/code-improvement";
import type { CodeStreamEvent } from "@/types/code-improvement";

interface Options {
  sessionId: string;
  /** Only connect while the session can still produce events. */
  enabled: boolean;
  onEvent?: (event: CodeStreamEvent) => void;
  /** Called on every (re)connect so the page can re-sync from REST — the DB is the source of truth. */
  onConnect?: () => void;
}

const MAX_EVENTS = 300;

/**
 * Live Code Improvement Studio events over WebSocket.
 * Reconnects with backoff while enabled; stops cleanly on unmount, on auth/ownership
 * rejection (close codes 4401/4404) or when disabled.
 */
export function useCodeImprovementStream({ sessionId, enabled, onEvent, onConnect }: Options) {
  const [connected, setConnected] = useState(false);
  const [events, setEvents] = useState<CodeStreamEvent[]>([]);
  const socket = useRef<WebSocket | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const retries = useRef(0);
  const active = useRef(false);
  const onEventRef = useRef(onEvent);
  const onConnectRef = useRef(onConnect);
  useEffect(() => { onEventRef.current = onEvent; }, [onEvent]);
  useEffect(() => { onConnectRef.current = onConnect; }, [onConnect]);

  const reconnect = useRef<() => void>(() => {});

  const connect = useCallback(() => {
    if (!active.current || !sessionId) return;
    const token = localStorage.getItem("access_token") ?? "";
    const ws = new WebSocket(wsUrl(sessionId, token));
    socket.current = ws;
    ws.onopen = () => {
      retries.current = 0;
      setConnected(true);
      onConnectRef.current?.();
    };
    ws.onmessage = (e) => {
      try {
        const event = JSON.parse(e.data) as CodeStreamEvent;
        setEvents((prev) => [...prev.slice(-(MAX_EVENTS - 1)), event]);
        onEventRef.current?.(event);
      } catch { /* ignore malformed */ }
    };
    ws.onclose = (e) => {
      setConnected(false);
      if (!active.current || e.code === 4401 || e.code === 4404) return;
      const delay = Math.min(15000, 1000 * 2 ** retries.current++);
      timer.current = setTimeout(() => reconnect.current(), delay);
    };
    ws.onerror = () => ws.close();
  }, [sessionId]);

  useEffect(() => {
    reconnect.current = connect;
    active.current = enabled;
    if (enabled) connect();
    return () => {
      active.current = false;
      clearTimeout(timer.current);
      socket.current?.close();
      socket.current = null;
    };
  }, [enabled, connect]);

  return { connected, events };
}
