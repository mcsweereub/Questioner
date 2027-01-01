// A turn to scroll to when the transcript view opens (set by a search hit or a quote elsewhere).
// Module state rather than the URL: the app never touches the URL.
let pending: number | null = null;

export function focusTurn(idx: number | null): void {
  pending = idx;
}

export function takeFocus(): number | null {
  const t = pending;
  pending = null;
  return t;
}
