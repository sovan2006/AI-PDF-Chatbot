import { useEffect, useId, useRef, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { ArrowRight, BookOpen, FileSearch, Files, Layers3, ScanSearch, Sparkles, UploadCloud, X, type LucideIcon } from 'lucide-react'
import { motion, useReducedMotion } from 'motion/react'

export const primary = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-primary px-4 font-semibold text-white shadow-sm transition-colors hover:bg-blue-700 disabled:bg-slate-500'
export const outline = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-line bg-surface px-4 font-semibold transition-colors hover:bg-soft'
export const field = 'min-h-11 rounded-xl border border-line bg-surface px-3 text-ink placeholder:text-muted'
export const card = 'rounded-2xl border border-line bg-surface'
export const repo = 'https://github.com/sovan2006/AI-PDF-Chatbot'

export function Github({ size = 18 }: { size?: number }) {
  return <svg aria-hidden="true" viewBox="0 0 24 24" width={size} height={size} fill="currentColor"><path d="M12 2a10 10 0 0 0-3.16 19.49c.5.09.68-.22.68-.48l-.01-1.86c-2.79.61-3.38-1.18-3.38-1.18-.46-1.15-1.11-1.46-1.11-1.46-.91-.62.07-.61.07-.61 1 .07 1.53 1.03 1.53 1.03.9 1.53 2.34 1.09 2.91.83.09-.65.35-1.09.63-1.34-2.23-.25-4.57-1.11-4.57-4.94 0-1.09.39-1.98 1.03-2.68-.1-.25-.45-1.27.1-2.64 0 0 .84-.27 2.75 1.02a9.6 9.6 0 0 1 5 0c1.91-1.29 2.75-1.02 2.75-1.02.55 1.37.2 2.39.1 2.64.64.7 1.03 1.59 1.03 2.68 0 3.84-2.34 4.68-4.58 4.93.36.31.68.92.68 1.85v2.75c0 .27.18.58.69.48A10 10 0 0 0 12 2Z"/></svg>
}

export function IconButton({ icon: Icon, label, className = '', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { icon: LucideIcon; label: string }) {
  return <button type="button" aria-label={label} title={label} className={`inline-grid size-11 shrink-0 place-items-center rounded-xl text-muted transition-colors hover:bg-soft hover:text-link disabled:opacity-50 ${className}`} {...props}><Icon size={18} strokeWidth={1.8} /></button>
}

export function Mark({ small = false }: { small?: boolean }) {
  return <span className={`grid shrink-0 place-items-center rounded-[11px] bg-linear-to-br from-blue-500 via-blue-600 to-indigo-700 text-white shadow-[0_3px_9px_#2563eb40] ${small ? 'size-8' : 'size-10'}`} aria-hidden>
    <svg viewBox="0 0 32 32" width={small ? 21 : 25} fill="none"><path d="M7.5 6.5h8l4 4v13h-12zM15.5 6.5v4h4M10.5 15h5.5m-5.5 4h4" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round"/><path d="M23.5 10.5c.6 2.6 1.4 3.4 4 4-2.6.6-3.4 1.4-4 4-.6-2.6-1.4-3.4-4-4 2.6-.6 3.4-1.4 4-4Z" fill="#c7e0ff"/><circle cx="24" cy="22" r="1.15" fill="#c7e0ff"/></svg>
  </span>
}

export function Brand() {
  return <><Mark /><span className="min-w-0"><span className="block whitespace-nowrap font-display text-[19px] leading-6 font-extrabold tracking-[-.045em]">DocuMind <span className="text-link">AI</span></span><span className="block whitespace-nowrap text-sm text-muted">Document intelligence</span></span></>
}

export function IntelligenceArt({ large = false }: { large?: boolean }) {
  const uid = useId()
  const id = (s: string) => `${uid}${s}`
  const paint = (s: string) => `url(#${id(s)})`
  return <svg className={`mx-auto block w-full overflow-visible ${large ? 'max-w-[540px]' : 'max-w-[340px]'}`} viewBox="0 0 360 164" aria-hidden="true">
    <defs>
      <radialGradient id={id('glow')}><stop stopColor="#a5c9ff" stopOpacity=".45"/><stop offset="1" stopColor="#c3d7ff" stopOpacity="0"/></radialGradient>
      <linearGradient id={id('paper')} x2="1" y2="1"><stop stopColor="#fff"/><stop offset="1" stopColor="#e7efff"/></linearGradient>
      <linearGradient id={id('deep')} x2="1" y2="1"><stop stopColor="#dceaff"/><stop offset="1" stopColor="#a8c4ff"/></linearGradient>
      <linearGradient id={id('icon')} x2="1" y2="1"><stop stopColor="#518eff"/><stop offset="1" stopColor="#394bdc"/></linearGradient>
      <filter id={id('shadow')} x="-50%" width="200%" y="-50%" height="220%"><feDropShadow dx="0" dy="8" stdDeviation="8" floodColor="#4270c9" floodOpacity=".18"/></filter>
      <pattern id={id('grain')} width="5" height="5" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".37" fill="#5684da" opacity=".21"/></pattern>
    </defs>
    <ellipse cx="180" cy="89" rx="161" ry="78" fill={paint('glow')}/>
    <g stroke="#a9c1eb" fill="none">
      <ellipse cx="180" cy="93" rx="118" ry="43" transform="rotate(-12 180 93)" strokeDasharray="4 5"/>
      <path d="M51 101h35l19-19h39m73-21h38l19-19h25M213 108h33l22 20h37M84 48h33l24 22" strokeDasharray="3 4"/>
      <circle cx="51" cy="101" r="3" fill="#b2cfff"/><circle cx="299" cy="42" r="3" fill="#9eb7fc"/><circle cx="305" cy="128" r="3" fill="#b2cfff"/><circle cx="84" cy="48" r="3" fill="#a4bfff"/>
    </g>
    <g className="animate-[float-paper_6s_ease-in-out_infinite]" filter={paint('shadow')}>
      <rect x="126" y="25" width="83" height="107" rx="12" transform="rotate(-15 167 78)" fill={paint('deep')} stroke="#abcbff"/>
      <rect x="150" y="24" width="82" height="105" rx="11" transform="rotate(15 191 77)" fill={paint('deep')} stroke="#afc8ff"/>
      <path d="M149 17h55l20 20v82a10 10 0 0 1-10 10h-65a10 10 0 0 1-10-10V27a10 10 0 0 1 10-10Z" fill={paint('paper')} stroke="#b5cdf8"/>
      <path d="M149 17h55l20 20v82a10 10 0 0 1-10 10h-65a10 10 0 0 1-10-10V27a10 10 0 0 1 10-10Z" fill={paint('grain')}/>
      <path d="M204 17v15a5 5 0 0 0 5 5h15" stroke="#b5cdf8" fill="#d7e6ff"/>
      <rect x="153" y="47" width="36" height="20" rx="5" fill={paint('icon')}/><text x="171" y="61" textAnchor="middle" fill="white" fontSize="10" fontWeight="700" fontFamily="Inter, sans-serif">PDF</text>
      <path d="M154 79h53m-53 10h43m-43 10h49m-49 10h29" stroke="#b3c9ed" strokeWidth="3" strokeLinecap="round"/>
      <rect x="212" y="82" width="45" height="45" rx="13" fill={paint('icon')} stroke="#789dff"/>
      <path d="M232 91c1.5 7 3.5 9 10 10-6.5 1.5-8.5 3.5-10 10-1.5-6.5-3.5-8.5-10-10 6.5-1 8.5-3 10-10Z" fill="#fff"/><path d="M245 105c.7 3.6 2 5 5.6 5.6-3.6.7-4.9 2-5.6 5.6-.7-3.6-2-4.9-5.6-5.6 3.6-.6 4.9-2 5.6-5.6Z" fill="#cddfff"/>
    </g>
    <g fill="#84aaff"><path d="M102 22v14m-7-7h14m170 41v12m-6-6h12" stroke="#84aaff" strokeWidth="1.5" strokeLinecap="round"/><circle cx="110" cy="127" r="3"/><circle cx="252" cy="22" r="2.5"/><circle cx="70" cy="69" r="2"/><circle cx="318" cy="83" r="2"/></g>
  </svg>
}

export function Modal({ title, close, children, wide = false }: { title: string; close: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.showModal()
    return () => { if (el.open) el.close() }
  }, [])
  return <dialog ref={ref} aria-labelledby={titleId} onCancel={event => { event.preventDefault(); close() }} onClick={event => { if (event.target === event.currentTarget) close() }}
    className={`m-auto max-h-[90dvh] w-[calc(100%-2rem)] overflow-auto rounded-2xl border border-line bg-surface text-ink shadow-2xl backdrop:bg-slate-950/55 ${wide ? 'max-w-4xl' : 'max-w-md'}`}>
    <div className="p-5"><header className="mb-3 flex items-center justify-between gap-3"><h2 className="text-xl font-extrabold" id={titleId}>{title}</h2><IconButton icon={X} label="Close dialog" onClick={close}/></header>{children}</div>
  </dialog>
}

export function Fade({ children, className = '' }: { children: ReactNode; className?: string }) {
  const reduced = useReducedMotion()
  return <motion.div className={className} initial={reduced ? false : { opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .2 }}>{children}</motion.div>
}

const features = [
  [Sparkles, 'Intelligent PDF Chat', 'Ask questions in plain language and get answers grounded in your PDFs.'],
  [ScanSearch, 'Hybrid Search', 'Find relevant passages with both semantic similarity and keyword matching.'],
  [FileSearch, 'Source Citations', 'Trace answers back to specific documents, pages, and chunks.'],
  [BookOpen, 'Persistent Knowledge Base', 'Index documents once and access them from your workspace again.'],
  [Files, 'Multi-PDF Indexing', 'Add multiple PDFs at a time to build a searchable collection.'],
  [Layers3, 'Document-specific Search', 'Search across your library or focus a question on a single PDF.'],
] as const

export function Landing({ launch }: { launch: () => void }) {
  return <div className="min-h-screen bg-canvas">
    <header className="border-b border-line bg-surface"><nav aria-label="Site navigation" className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-4 lg:px-10"><div className="flex items-center gap-3"><Brand/></div><div className="flex flex-wrap items-center gap-1 sm:gap-4"><a className="inline-flex min-h-11 items-center px-2 text-muted hover:text-link" href="#about-features">Features</a><a className="inline-flex min-h-11 items-center px-2 text-muted hover:text-link" href="#about-process">How it works</a><a className="inline-flex min-h-11 items-center px-2 text-muted hover:text-link" href={repo} target="_blank" rel="noreferrer">GitHub</a><button className={primary} onClick={launch}>Launch Workspace <ArrowRight size={16}/></button></div></nav></header>
    <main>
      <section className="border-b border-line bg-[radial-gradient(ellipse_at_75%_38%,var(--soft),transparent_65%)]">
        <div className="mx-auto grid max-w-7xl items-center gap-8 px-5 py-16 md:grid-cols-2 md:px-10 lg:py-28">
          <Fade><div className="mb-5 inline-flex items-center gap-2 rounded-full border border-line bg-surface px-3 py-1.5 font-semibold text-link"><Sparkles size={15}/> Document intelligence workspace</div><h1 className="max-w-xl text-4xl leading-[1.1] font-extrabold tracking-[-.055em] md:text-6xl">Your Documents.<br/>Your Knowledge.<br/><span className="text-link">Your AI.</span></h1><p className="mt-5 max-w-md text-base leading-7 text-muted">Upload documents, ask intelligent questions, and discover answers grounded in your own knowledge base.</p><div className="mt-7 flex flex-wrap gap-3"><button className={primary} onClick={launch}>Start Exploring <ArrowRight size={17}/></button><a className={outline} href={repo} target="_blank" rel="noreferrer"><Github size={17}/> Explore GitHub</a></div></Fade>
          <IntelligenceArt large/>
        </div>
      </section>
      <section id="about-features" className="mx-auto max-w-7xl px-5 py-16 md:px-10"><h2 className="text-3xl font-extrabold tracking-tight">Built for working with documents</h2><div className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{features.map(([Icon, label, copy]) => <article className={`${card} p-6`} key={label}><Icon className="text-link" size={23}/><h3 className="mt-4 text-lg font-extrabold">{label}</h3><p className="mt-2 leading-6 text-muted">{copy}</p></article>)}</div></section>
      <section id="about-process" className="border-y border-line bg-surface"><div className="mx-auto max-w-7xl px-5 py-12 md:px-10"><h2 className="text-3xl font-extrabold tracking-tight">How it works</h2><ol className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{['Upload PDF', 'Process Knowledge', 'Ask Questions', 'Get Grounded Answers'].map((label, i) => <li className="flex min-h-20 items-center gap-3 rounded-xl border border-line p-4 font-semibold" key={label}><span className="grid size-9 shrink-0 place-items-center rounded-lg bg-soft font-mono text-link">0{i + 1}</span>{label}</li>)}</ol></div></section>
    </main>
    <footer className="mx-auto flex max-w-7xl flex-wrap justify-between gap-3 px-5 py-7 text-muted md:px-10"><span>DocuMind AI · Turn documents into knowledge.</span><a className="inline-flex items-center gap-2 hover:text-link" href={repo} target="_blank" rel="noreferrer"><UploadCloud size={16}/> Built by Sovan Barik</a></footer>
  </div>
}
