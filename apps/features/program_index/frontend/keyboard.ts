// Let the Windows IME consume Enter while it is committing a candidate.
export function confirmOnEnter(event: KeyboardEvent, confirm: () => void) {
  if (event.isComposing || event.keyCode === 229 || event.repeat) return;
  event.preventDefault();
  confirm();
}
