// The microphone side of a call, as a React hook. Recording happens in the backend (MyHub's module
// browser denies microphone access to pages): this starts/stops it and polls its state for the level
// meter, the live transcript and the silence countdown.
import { useCallback, useEffect, useRef, useState } from "react";
import type { Api } from "./api";
import type { RecordingState, VoiceResult } from "./types";

export type MicPhase = "idle" | "starting" | "listening" | "finishing";

const POLL_MS = 140;

export function useRecorder(api: Api, sessionId: number, onAutoEnd: () => void) {
  const [phase, setPhase] = useState<MicPhase>("idle");
  const [rec, setRec] = useState<RecordingState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = useRef<string | null>(null);
  const autoEnd = useRef(onAutoEnd);
  autoEnd.current = onAutoEnd;

  useEffect(() => {
    if (phase !== "listening") return;
    let alive = true;
    let fired = false;
    const t = window.setInterval(() => {
      api.voiceState().then(
        (r) => {
          if (!alive) return;
          if (!r.recording || r.recording.id !== id.current) return;
          setRec(r.recording);
          if ((r.recording.auto_end || r.recording.limit_reached) && !fired) {
            fired = true;
            autoEnd.current();
          }
        },
        () => undefined,
      );
    }, POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [api, phase]);

  /** True once listening. */
  const start = useCallback(async (): Promise<boolean> => {
    if (id.current) return true;
    setError(null);
    setPhase("starting");
    try {
      const r = await api.voiceStart(sessionId);
      id.current = r.recording.id;
      setRec(r.recording);
      setPhase("listening");
      return true;
    } catch (e) {
      setError(String((e as Error).message ?? e));
      setPhase("idle");
      return false;
    }
  }, [api, sessionId]);

  /** Stop listening and get the answer's text (null if nothing was recording). */
  const stop = useCallback(async (): Promise<VoiceResult | null> => {
    const current = id.current;
    if (!current) return null;
    setPhase("finishing");
    try {
      return await api.voiceStop(current);
    } catch (e) {
      setError(String((e as Error).message ?? e));
      return null;
    } finally {
      id.current = null;
      setRec(null);
      setPhase("idle");
    }
  }, [api]);

  const cancel = useCallback(() => {
    const current = id.current;
    id.current = null;
    setRec(null);
    setPhase("idle");
    if (current) api.voiceCancel(current).catch(() => undefined);
  }, [api]);

  // Leaving the call never leaves the microphone open.
  useEffect(
    () => () => {
      if (id.current) api.voiceCancel(id.current).catch(() => undefined);
    },
    [api],
  );

  return { phase, rec, error, setError, start, stop, cancel };
}
