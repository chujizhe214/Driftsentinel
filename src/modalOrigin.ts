export interface ModalOrigin {
  bounds: { left: number; top: number; width: number; height: number }
  returnFocus?: HTMLElement
}

export function captureModalOrigin(source: Event | HTMLElement | null | undefined, previous?: ModalOrigin) {
  const trigger = source instanceof Event ? source.currentTarget : source
  if (!(trigger instanceof HTMLElement)) return previous
  const { left, top, width, height } = trigger.getBoundingClientRect()
  return {
    bounds: { left, top, width, height },
    returnFocus: previous?.returnFocus ?? trigger,
  }
}
