/** Minutes and seconds, as shown in the pill: 7000 ms is "0:07". */
export function elapsed(ms: number): string {
  const seconds = Math.floor(Math.max(0, ms) / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** The quiet detail beside the step title. */
export function stepMeta(step: number, ms: number): string {
  return `step ${step} · ${elapsed(ms)}`;
}

/** How long a task took, as shown in History: 12000 ms is "12s", 65000 ms is "1m 5s". */
function duration(ms: number): string {
  const seconds = Math.floor(Math.max(0, ms) / 1000);
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

/** The quiet detail under a History entry. Entries written before durations were kept have none to show. */
export function historyMeta(steps: number, durationMs?: number | null): string {
  const counted = steps === 1 ? "1 step" : `${steps} steps`;
  return durationMs === undefined || durationMs === null ? counted : `${counted} · ${duration(durationMs)}`;
}
