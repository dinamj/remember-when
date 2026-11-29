// The demo account's "not part of the demo" dialog (components/NotInDemo.tsx): which action opened it, or null.
// The demo account (backend/demo.py) can open and watch its one day, nothing else.

let open: string | null = null
const listeners = new Set<() => void>()

function tell(): void {
  listeners.forEach((fn) => fn())
}

/** Opens the dialog; what: the action in a few words, e.g. "Building the day again". */
export function notInDemo(what: string): void {
  open = what
  tell()
}

export function closeNotInDemo(): void {
  open = null
  tell()
}

export function subscribeNotInDemo(fn: () => void): () => void {
  listeners.add(fn)
  return () => void listeners.delete(fn)
}

export const notInDemoState = (): string | null => open
