"use client";

import { useEffect, useId, useRef, useState } from "react";

type Option = { value: string; label: string };
export function SelectMenu({ options, value, defaultValue, onChange, name, label, placeholder = "Select an option", compact = false }: { options: Option[]; value?: string; defaultValue?: string; onChange?: (value: string) => void; name?: string; label: string; placeholder?: string; compact?: boolean }) {
  const [internal, setInternal] = useState(defaultValue ?? "");
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const selected = value ?? internal;
  const choose = (next: string) => { setInternal(next); onChange?.(next); setOpen(false); trigger.current?.focus(); };
  useEffect(() => {
    const dismiss = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, []);
  return <div className={`select-menu ${compact ? "select-menu-compact" : ""}`} ref={root} onKeyDown={(event) => {
    if (event.key === "Escape") { setOpen(false); trigger.current?.focus(); }
    if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) && options.length) {
      event.preventDefault();
      const index = options.findIndex((option) => option.value === selected);
      const next = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1 : event.key === "ArrowDown" ? Math.min(index + 1, options.length - 1) : Math.max(index - 1, 0);
      choose(options[next].value);
    }
  }}>
    {name && <input type="hidden" name={name} value={selected} />}
    <button type="button" ref={trigger} className="select-trigger" aria-label={label} aria-haspopup="listbox" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}><span>{options.find((option) => option.value === selected)?.label ?? placeholder}</span><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg></button>
    {open && <div className="select-options" id={id} role="listbox" aria-label={label}>{options.map((option) => <button type="button" role="option" aria-selected={option.value === selected} key={option.value} onClick={() => choose(option.value)}>{option.label}{option.value === selected && <span aria-hidden="true">✓</span>}</button>)}</div>}
  </div>;
}
