import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

/** A button that opens a small panel below it: a menu of actions (`menu`) or a panel of controls. It closes on Escape,
 *  on a click outside and, for a menu, once an item was chosen; focus returns to the button. */
export function Popover({ label, title, className = "", buttonClassName = "btn", align = "end", menu = false, disabled = false, children }: {
  label: ReactNode; title: string; className?: string; buttonClassName?: string; align?: "start" | "end"; menu?: boolean; disabled?: boolean;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();
  const close = (refocus = true) => { setOpen(false); if (refocus) button.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    if (menu) root.current?.querySelector<HTMLElement>('[role="menuitem"]:not(:disabled)')?.focus();
    return () => document.removeEventListener("mousedown", outside);
  }, [open, menu]);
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
    {open && <div id={id} className={`om-pop-panel align-${align}`} role={menu ? "menu" : "dialog"} aria-label={title}>{children(() => close())}</div>}
  </div>;
}
