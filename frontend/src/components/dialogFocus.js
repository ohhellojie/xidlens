// Keep keyboard navigation inside the active dialog, including the log drawer.
export function keepFocus(event) {
  if (event.key !== 'Tab') return;
  const box = event.currentTarget;
  const controls = [...box.querySelectorAll('button:enabled, a[href], input:enabled, textarea:enabled, summary, [tabindex="0"]')]
    .filter(el => el.getClientRects().length && el.tabIndex >= 0);
  const current = controls.indexOf(document.activeElement);
  if (current < 0 || (event.shiftKey ? current === 0 : current === controls.length - 1)) {
    event.preventDefault();
    controls.at(event.shiftKey ? -1 : 0)?.focus();
  }
}
