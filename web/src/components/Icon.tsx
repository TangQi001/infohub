import {
  Activity, Archive, Bot, Copy, KeyRound, Plug, Square, Loader2, CircleX, CircleCheck, ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUpRight,
  BookOpen, Check, CheckCheck, ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, CircleHelp,
  Clock3, Command, Compass, Database, ExternalLink, Eye, FileText, Folder,
  CodeXml, Globe2, GripVertical, House, Inbox, Languages, LayoutDashboard,
  Library, ListFilter, Menu, MessageCircle, Monitor, Moon, MoreHorizontal, Network,
  PanelsTopLeft, Pause, Pencil, Play, Plus, Radar, RefreshCw, Rss, Search, Send, Settings2,
  ShieldCheck, SlidersHorizontal, Sparkles, Star, StickyNote, Sun, Trash2, Video, X, Lock, Crown, Ticket, Highlighter,
  type LucideProps,
} from 'lucide-react'

const icons = {
  activity: Activity, archive: Archive, download: ArrowDownToLine,
  back: ArrowLeft, arrow: ArrowRight, arrowUp: ArrowUpRight, book: BookOpen,
  check: Check, checks: CheckCheck, down: ChevronDown, right: ChevronRight,
  collapseAll: ChevronsDownUp, expandAll: ChevronsUpDown,
  help: CircleHelp, clock: Clock3, command: Command, compass: Compass,
  database: Database, external: ExternalLink, file: FileText, folder: Folder,
  github: CodeXml, globe: Globe2, grip: GripVertical, home: House, inbox: Inbox,
  languages: Languages, dashboard: LayoutDashboard, library: Library,
  filter: ListFilter, menu: Menu, message: MessageCircle, monitor: Monitor, moon: Moon,
  more: MoreHorizontal, network: Network, panels: PanelsTopLeft, plus: Plus,
  eye: Eye, pause: Pause, edit: Pencil, play: Play, trash: Trash2,
  radar: Radar, refresh: RefreshCw, rss: Rss, search: Search, send: Send,
  settings: Settings2, shield: ShieldCheck, sliders: SlidersHorizontal,
  sparkles: Sparkles, star: Star, note: StickyNote, highlight: Highlighter, sun: Sun, video: Video, close: X,
  lock: Lock, crown: Crown, ticket: Ticket,
  bot: Bot, copy: Copy, key: KeyRound, plug: Plug, stop: Square, spinner: Loader2, fail: CircleX, ok: CircleCheck,
}
export type IconName = keyof typeof icons
export default function Icon({ name, size = 18, strokeWidth = 1.7, ...props }: LucideProps & { name: IconName }) {
  const Component = icons[name]
  return <Component size={size} strokeWidth={strokeWidth} aria-hidden="true" {...props} />
}
export function HubMark({ size = 30 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
    <rect x="2" y="2" width="28" height="28" rx="9" fill="currentColor" />
    <path d="M10 10v12m12-12v12M10 16h12" stroke="var(--surface)" strokeWidth="3" strokeLinecap="round" />
    <circle cx="22" cy="10" r="3" fill="#e4ab76" />
  </svg>
}
const symbolMap: Record<string, IconName> = {
  '🧠':'sparkles','🛠️':'settings','🎨':'panels','📦':'archive','👤':'shield','🧰':'settings',
  '🏠':'home','🗞️':'inbox','📰':'file','🎯':'radar','⭐':'star','🧩':'panels',
  '🧭':'compass','📚':'library','📡':'rss','🔀':'network','🎬':'video','📤':'send',
  '🗂️':'archive','📝':'file','🚀':'send','⚙️':'settings','🗺️':'globe',
  '📥':'download','🌐':'languages','📬':'inbox','🔥':'activity','⏱':'clock',
  '🤖':'sparkles','🧪':'activity','💡':'sun','📈':'activity','💰':'database','🌍':'globe',
  '💬':'message','🔌':'plug','🔑':'key','👥':'shield','👑':'crown',
}
export function SymbolIcon({ symbol, size = 17 }: { symbol: string; size?: number }) {
  return <Icon name={symbolMap[symbol] || 'folder'} size={size} />
}
