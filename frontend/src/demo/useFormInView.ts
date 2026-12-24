import { useEffect, useRef } from "react";

/** Scrolls only the panel the form is in (else the window). `scrollIntoView` would also move clipped ancestors, such as a page that
 *  fills the window, and leave its header out of sight. */
function reveal(form: HTMLElement) {
  let box = form.parentElement;
  while (box && !/auto|scroll/.test(getComputedStyle(box).overflowY)) box = box.parentElement;
  const at = form.getBoundingClientRect();
  const view = box ? box.getBoundingClientRect() : { top: document.querySelector(".rex-top")?.getBoundingClientRect().bottom ?? 0, bottom: window.innerHeight };
  if (at.top >= view.top && at.bottom <= view.bottom) return; // already wholly visible
  (box ?? window).scrollBy?.({ top: at.top - view.top - 12 });
}

/** A form that opens because the user asked for it (`ask`) is brought into view and gets the focus, so it never opens outside the
 *  visible part of a scrolled panel. A form that is only shown again with its unsaved text leaves the focus where it is. */
export function useFormInView(open: unknown) {
  const ref = useRef<HTMLDivElement>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (!open || !asked.current) return;
    asked.current = false;
    if (ref.current) reveal(ref.current);
    ref.current?.querySelector<HTMLElement>("input:not([type=radio]), textarea, select")?.focus({ preventScroll: true });
  }, [open]);
  return { ref, ask: (run: () => void) => { asked.current = true; run(); } };
}
