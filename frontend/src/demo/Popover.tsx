import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

const EDGE = 8; // px kept free between the panel and the edge of the area it must stay inside

/** The area the panel can be seen in: the viewport, narrowed by every ancestor that clips its overflow (a panel with
 *  `overflow: hidden`, a scroll container). A panel placed by CSS alone is cut off there. */
function visibleArea(from: HTMLElement) {
  const area = { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
  for (let el = from.parentElement; el; el = el.parentElement) {
    const s = getComputedStyle(el);
    if (s.overflowX === "visible" && s.overflowY === "visible") continue;
    const r = el.getBoundingClientRect();
    area.left = Math.max(area.left, r.left); area.top = Math.max(area.top, r.top);
    area.right = Math.min(area.right, r.right); area.bottom = Math.min(area.bottom, r.bottom);
  }
  return area;
}

/** Keep an open panel wholly visible, wherever its button stands: open it on the side of the button with more room when
 *  it does not fit on its own side (then scroll inside it if it fits on neither), and shift it sideways into the area. */
export function placePanel(panel: HTMLElement, button: HTMLElement): void {
  panel.classList.remove("flip-up", "flip-down");
  panel.style.translate = ""; panel.style.maxHeight = ""; panel.style.overflowY = "";
  const area = visibleArea(panel), b = button.getBoundingClientRect();
  let r = panel.getBoundingClientRect();
  if (!r.width || area.right <= area.left || area.bottom <= area.top) return; // not laid out (hidden, or no layout engine)
  const below = area.bottom - b.bottom - EDGE, above = b.top - area.top - EDGE;
  const down = r.top >= b.top; // the side the stylesheet opens it on
  if (down && r.bottom > area.bottom - EDGE && above > below) panel.classList.add("flip-up");
  else if (!down && r.top < area.top + EDGE && below > above) panel.classList.add("flip-down");
  r = panel.getBoundingClientRect();
  const room = r.top >= b.top ? area.bottom - EDGE - r.top : r.bottom - area.top - EDGE; // from its anchored edge
  if (r.height > room) { panel.style.maxHeight = `${Math.max(120, Math.floor(room))}px`; panel.style.overflowY = "auto"; }
  let dx = 0;
  if (r.right > area.right - EDGE) dx = area.right - EDGE - r.right;
  if (r.left + dx < area.left + EDGE) dx = area.left + EDGE - r.left;
  if (dx) panel.style.translate = `${Math.round(dx)}px 0`;
}

/** A button that opens a small panel below it: a menu of actions (`menu`) or a panel of controls. It closes on Escape,
 *  on a click outside and, for a menu, once an item was chosen; focus returns to the button. The open panel stays
 *  within the visible area however the button's row wraps or the window, panel or zoom changes (`placePanel`). */
export function Popover({ label, title, className = "", buttonClassName = "btn", align = "end", menu = false, disabled = false, children }: {
  label: ReactNode; title: string; className?: string; buttonClassName?: string; align?: "start" | "end"; menu?: boolean; disabled?: boolean;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const close = (refocus = true) => { setOpen(false); if (refocus) button.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    if (menu) root.current?.querySelector<HTMLElement>('[role="menuitem"]:not(:disabled)')?.focus();
    return () => document.removeEventListener("mousedown", outside);
  }, [open, menu]);
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => { if (panel.current && button.current) placePanel(panel.current, button.current); };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place); // e.g. the splitter moves
    if (watch && root.current?.parentElement) watch.observe(root.current.parentElement);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); watch?.disconnect(); };
  }, [open]);
  const keys = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" && open) { e.stopPropagation(); close(); return; }
    if (!menu || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    const items = [...(root.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)') ?? [])];
    if (!items.length) return;
    e.preventDefault();
    const at = items.indexOf(document.activeElement as HTMLElement);
    items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
  };
  return <div className={`om-pop ${className}`} ref={root} onKeyDown={keys}>
    <button type="button" ref={button} className={buttonClassName} aria-haspopup={menu ? "menu" : "dialog"} aria-expanded={open} aria-controls={open ? id : undefined}
      title={title} aria-label={typeof label === "string" ? undefined : title} disabled={disabled} onClick={() => setOpen(o => !o)}>{label}</button>
    {open && <div id={id} ref={panel} className={`om-pop-panel align-${align}`} role={menu ? "menu" : "dialog"} aria-label={title}>{children(() => close())}</div>}
  </div>;
}
