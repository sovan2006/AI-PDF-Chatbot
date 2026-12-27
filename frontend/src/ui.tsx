import { useEffect, useRef, type ReactNode } from 'react'
import { X, FileText } from 'lucide-react'
import { Link } from 'react-router'

export const action = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-3 font-semibold transition-colors hover:bg-rail'
export const outline = `${action} border border-line bg-paper`
export const primary = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-[#a44024] px-4 font-semibold text-white transition-colors hover:bg-[#86331d] disabled:opacity-50'
export const field = 'min-h-11 w-full rounded-lg border border-line bg-paper px-3 text-ink placeholder:text-muted'

export function Brand({ mark = false }: { mark?: boolean }) {
  return <Link to="/product" className="inline-flex min-h-11 shrink-0 items-center gap-2.5 self-start" aria-label="DocuMind AI product home">
    <span className="grid size-9 place-items-center rounded-[10px] bg-[#ac482b] text-white">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 3.5h8l4 4V20.5H6zM14 3.5V8h4M9.4 14.8l3.2-3.3 2.5 4.3" stroke="currentColor" strokeWidth="1.35" strokeLinejoin="round"/><circle cx="9.4" cy="14.8" r="1.25" fill="currentColor"/><circle cx="12.6" cy="11.5" r="1.25" fill="currentColor"/><circle cx="15.1" cy="15.8" r="1.25" fill="currentColor"/></svg>
    </span>
    {!mark && <span className="whitespace-nowrap font-display text-[19px] font-extrabold tracking-[-.055em]">DocuMind <span className="text-accent">AI</span></span>}
  </Link>
}
export function IconButton({ label, children, onClick, pressed, className = '', disabled }: { label: string; children: ReactNode; onClick?: () => void; pressed?: boolean; className?: string; disabled?: boolean }) {
  return <button type="button" disabled={disabled} aria-label={label} aria-pressed={pressed} title={label} onClick={onClick} className={`inline-grid size-11 shrink-0 place-items-center rounded-lg text-muted transition-colors hover:bg-rail hover:text-ink disabled:opacity-45 ${className}`}>{children}</button>
}
export function FileIcon({ className = '' }: { className?: string }) {
  return <span className={`grid size-10 shrink-0 place-items-center rounded-lg bg-tint text-accent ${className}`}><FileText size={19} strokeWidth={1.7} /></span>
}
export function Dialog({ title, children, onClose, wide = false }: { title: string; children: ReactNode; onClose: () => void; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const dialog = ref.current; dialog?.showModal(); return () => { dialog?.close() } }, [])
  return <dialog ref={ref} aria-label={title} onCancel={e => { e.preventDefault(); onClose() }} onClick={e => { if (e.target === e.currentTarget) onClose() }} className={`m-auto max-h-[92dvh] w-[calc(100%-2rem)] ${wide ? 'max-w-5xl' : 'max-w-lg'} overflow-auto rounded-2xl border border-line bg-paper p-0 text-ink shadow-xl backdrop:bg-black/40`}>
    <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-line bg-paper py-1 pr-2 pl-5"><h2 className="min-w-0 truncate font-display text-lg font-extrabold">{title}</h2><IconButton label="Close dialog" onClick={onClose}><X size={19}/></IconButton></div>
    {children}
  </dialog>
}
