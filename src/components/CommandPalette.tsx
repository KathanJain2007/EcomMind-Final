/**
 * Command palette (⌘K / Ctrl+K) and keyboard shortcuts.
 *
 * One place to jump to any page, product, supplier or negotiation and to run
 * the common actions. Single-key shortcuts ("/", "?", "g" then a letter) are
 * ignored while typing in a field or while another dialog is open.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  Activity, BarChart3, Bot, Boxes, Calculator, CheckCheck, ClipboardList, Factory, Flame, Handshake, Keyboard,
  LayoutDashboard, Moon, Package, Pause, Play, Plus, RefreshCw, Settings, ShieldCheck, ShoppingBag, Sparkles, Sun,
  Upload, Wallet, PiggyBank, HandCoins, PackageX,
} from 'lucide-react'
import {
  Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandSeparator, CommandShortcut,
} from '@/components/ui/command'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useApp } from '@/store/AppContext'
import { useTheme } from '@/store/ThemeContext'
import { useApiQuery } from '@/store/DataStore'
import type { ApiNegotiation, ApiProduct, ApiSupplier } from '@/lib/api'
import { MOD_KEY, OPEN_COMMAND_PALETTE } from '@/lib/commandPalette'
import { useRunAgentCheck } from '@/hooks/useRunAgentCheck'
import { formatPaise } from '@/lib/format'
import { ProductIcon } from '@/components/common'

const PAGES = [
  { route: '/overview', label: 'Overview', icon: LayoutDashboard, key: 'o' },
  { route: '/inventory', label: 'Inventory', icon: Package, key: 'i' },
  { route: '/analytics', label: 'Sales Analytics', icon: BarChart3, key: 'a' },
  { route: '/insights', label: 'AI Insights', icon: Sparkles },
  { route: '/selling', label: 'Selling & Marketplaces', icon: ShoppingBag, key: 's' },
  { route: '/cod', label: 'COD & Returns', icon: PackageX },
  { route: '/festivals', label: 'Festival Intelligence', icon: Flame, key: 'f' },
  { route: '/agents', label: 'Agent Marketplace', icon: Bot },
  { route: '/suppliers', label: 'Supplier Marketplace', icon: Factory, key: 'p' },
  { route: '/negotiations', label: 'Negotiations', icon: Handshake, key: 'n' },
  { route: '/activity', label: 'Agent Activity', icon: Activity, key: 'l' },
  { route: '/profit', label: 'Profit & Loss', icon: PiggyBank },
  { route: '/payouts', label: 'Payouts', icon: HandCoins },
  { route: '/wallet', label: 'Wallet & Transactions', icon: Wallet, key: 'w' },
  { route: '/escrow', label: 'Escrow', icon: ShieldCheck, key: 'e' },
  { route: '/import', label: 'Import Data', icon: Upload },
  { route: '/settings', label: 'Settings', icon: Settings, key: 't' },
] as const

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/**
 * Word-prefix matching instead of cmdk's default fuzzy match, which ranked
 * "Switch to dark theme" first for "ear" (via app-EAR-ance). Every query word
 * must start a word in the label or keywords; label matches rank highest, so
 * the group holding the best match moves to the top.
 */
function paletteFilter(value: string, search: string, keywords?: string[]) {
  const q = search.trim().toLowerCase()
  if (!q) return 1
  const label = value.toLowerCase()
  const all = `${label} ${(keywords ?? []).join(' ').toLowerCase()}`
  const words = q.split(/\s+/)
  if (!words.every((w) => new RegExp(`(^|[^a-z0-9])${escapeRe(w)}`).test(all))) return label.includes(q) ? 0.3 : 0
  if (label.startsWith(q)) return 1
  if (new RegExp(`(^|[^a-z0-9])${escapeRe(q)}`).test(label)) return 0.9
  return words.every((w) => new RegExp(`(^|[^a-z0-9])${escapeRe(w)}`).test(label)) ? 0.75 : 0.5
}

function isTyping(target: EventTarget | null) {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))
}

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-border bg-secondary px-1.5 font-mono text-[10px] font-medium text-muted-foreground">
      {children}
    </kbd>
  )
}

export function CommandPalette() {
  const navigate = useNavigate()
  const { agentStatus, setAgentStatus } = useApp()
  const { runCheck } = useRunAgentCheck()
  const { effectiveTheme, setTheme } = useTheme()
  const [open, setOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const pendingG = useRef(0)

  // Products are already cached by the header and pages; the rest load when the palette opens.
  const productsQ = useApiQuery<{ products: ApiProduct[] }>('/api/products', ['products'])
  const suppliersQ = useApiQuery<{ suppliers: ApiSupplier[] }>(open ? '/api/suppliers' : null, ['suppliers'])
  const negotiationsQ = useApiQuery<{ negotiations: ApiNegotiation[] }>(open ? '/api/negotiations' : null, ['negotiations'])

  useEffect(() => {
    const show = () => setOpen(true)
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((o) => !o)
        return
      }
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target)) return
      if (document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"]')) return
      if (e.key === '/') { e.preventDefault(); setOpen(true); return }
      if (e.key === '?') { e.preventDefault(); setHelpOpen(true); return }
      if (e.key === 'g') { pendingG.current = Date.now(); return }
      if (pendingG.current && Date.now() - pendingG.current < 1500) {
        pendingG.current = 0
        const page = PAGES.find((p) => 'key' in p && p.key === e.key.toLowerCase())
        if (page) { e.preventDefault(); navigate(page.route) }
      }
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener(OPEN_COMMAND_PALETTE, show)
    return () => { window.removeEventListener('keydown', onKey); window.removeEventListener(OPEN_COMMAND_PALETTE, show) }
  }, [navigate])

  const run = useCallback((fn: () => void) => { setOpen(false); fn() }, [])

  const products = productsQ.data?.products ?? []
  const suppliers = suppliersQ.data?.suppliers ?? []
  const negotiations = (negotiationsQ.data?.negotiations ?? []).slice(0, 8)

  return (
    <>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="top-[18%] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-xl" showCloseButton={false}>
          <DialogHeader className="sr-only">
            <DialogTitle>Search EcomMind</DialogTitle>
            <DialogDescription>Jump to a page, product, supplier or negotiation, or run an action.</DialogDescription>
          </DialogHeader>
          <Command filter={paletteFilter} className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-muted-foreground [&_[cmdk-group]]:px-2 [&_[cmdk-input-wrapper]]:h-12 [&_[cmdk-item]]:px-2 [&_[cmdk-item]]:py-2.5 [&_[cmdk-item]_svg]:h-4 [&_[cmdk-item]_svg]:w-4">
        <CommandInput placeholder="Search pages, products, suppliers, actions…" className="h-12 outline-none focus:outline-none focus-visible:outline-none" />
        <CommandList className="max-h-[min(420px,60vh)]">
          <CommandEmpty>No matches. Try a product name, SKU or page.</CommandEmpty>

          <CommandGroup heading="Quick actions">
            <CommandItem value="Add a product" keywords={['new', 'create', 'catalogue']} onSelect={() => run(() => navigate('/inventory?new=1'))}>
              <Plus /> Add a product
            </CommandItem>
            <CommandItem value="Plan restocks" keywords={['reorder', 'purchase', 'stock', 'buy']} onSelect={() => run(() => navigate('/inventory?plan=1'))}>
              <ClipboardList /> Plan restocks (reorder plan)
            </CommandItem>
            <CommandItem value="Channel profit calculator" keywords={['margin', 'fees', 'commission', 'marketplace']} onSelect={() => run(() => navigate('/selling?tab=profit'))}>
              <Calculator /> Channel profit calculator
            </CommandItem>
            <CommandItem value="Run an agent check now" keywords={['restock', 'reprice', 'agent']} onSelect={() => run(() => { void runCheck() })}>
              <RefreshCw /> Run an agent check now
            </CommandItem>
            <CommandItem value="Review approvals" keywords={['queue', 'pending', 'approve']} onSelect={() => run(() => navigate('/activity?tab=approvals'))}>
              <CheckCheck /> Review approvals
            </CommandItem>
            <CommandItem
              value={agentStatus === 'active' ? 'Pause EcomMind' : 'Resume EcomMind'}
              keywords={['agent', 'stop', 'kill', 'start']}
              onSelect={() => run(() => { void setAgentStatus(agentStatus === 'active' ? 'paused' : 'active') })}
            >
              {agentStatus === 'active' ? <Pause /> : <Play />} {agentStatus === 'active' ? 'Pause EcomMind' : 'Resume EcomMind'}
            </CommandItem>
            <CommandItem value={`Switch to ${effectiveTheme === 'dark' ? 'light' : 'dark'} theme`} keywords={['theme', 'appearance', 'mode']} onSelect={() => run(() => setTheme(effectiveTheme === 'dark' ? 'light' : 'dark'))}>
              {effectiveTheme === 'dark' ? <Sun /> : <Moon />} Switch to {effectiveTheme === 'dark' ? 'light' : 'dark'} theme
            </CommandItem>
            <CommandItem value="Keyboard shortcuts" keywords={['help', 'keys', 'hotkeys']} onSelect={() => run(() => setHelpOpen(true))}>
              <Keyboard /> Keyboard shortcuts <CommandShortcut>?</CommandShortcut>
            </CommandItem>
          </CommandGroup>

          <CommandSeparator />
          <CommandGroup heading="Pages">
            {PAGES.map((p) => (
              <CommandItem key={p.route} value={`Go to ${p.label}`} onSelect={() => run(() => navigate(p.route))}>
                <p.icon /> {p.label}
                {'key' in p && <CommandShortcut>G {p.key.toUpperCase()}</CommandShortcut>}
              </CommandItem>
            ))}
          </CommandGroup>

          {products.length > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Products">
                {products.map((p) => (
                  <CommandItem key={p.sku} value={`${p.name} ${p.sku}`} keywords={[p.category, p.status]} onSelect={() => run(() => navigate(`/inventory?sku=${encodeURIComponent(p.sku)}`))}>
                    <ProductIcon icon={p.icon} className="h-7 w-7 rounded-lg [&_svg]:!h-3.5 [&_svg]:!w-3.5" />
                    <span className="min-w-0 flex-1 truncate">{p.name}</span>
                    <span className="font-mono text-[11px] text-muted-foreground">{p.sku}</span>
                    <span className="tabular whitespace-nowrap text-right text-xs text-muted-foreground">{p.stock} in stock</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}

          {suppliers.length > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Suppliers">
                {suppliers.map((s) => (
                  <CommandItem key={s.id} value={`Request quotation ${s.name}`} keywords={[s.location, ...s.catalogue]} onSelect={() => run(() => navigate(`/suppliers?rfq=${encodeURIComponent(s.id)}`))}>
                    <Factory />
                    <span className="min-w-0 flex-1 truncate">{s.name}</span>
                    <span className="text-[11px] text-muted-foreground">{s.location} · ★ {s.rating}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}

          {negotiations.length > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Negotiations">
                {negotiations.map((n) => (
                  <CommandItem key={n.id} value={`${n.id} ${n.productName} ${n.supplierName}`} keywords={[n.statusLabel]} onSelect={() => run(() => navigate(`/negotiations/${n.id}`))}>
                    <Handshake />
                    <span className="min-w-0 flex-1 truncate">{n.productName} · {n.quantity} units · {n.supplierName.split('—')[0].trim()}</span>
                    <span className="text-[11px] text-muted-foreground">
                      {n.agreedUnitPrice ? `${formatPaise(n.agreedUnitPrice)}/unit · ` : ''}{n.statusLabel}
                    </span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}
        </CommandList>
        <div className="flex items-center gap-3 border-t border-border px-3 py-2 text-[11px] text-muted-foreground">
          <span className="flex items-center gap-1"><Kbd>↑</Kbd><Kbd>↓</Kbd> move</span>
          <span className="flex items-center gap-1"><Kbd>↵</Kbd> open</span>
          <span className="flex items-center gap-1"><Kbd>esc</Kbd> close</span>
          <span className="ml-auto flex items-center gap-1"><Boxes className="h-3 w-3" aria-hidden /> {products.length} products</span>
        </div>
          </Command>
        </DialogContent>
      </Dialog>

      <Dialog open={helpOpen} onOpenChange={setHelpOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Keyboard className="h-4 w-4" aria-hidden /> Keyboard shortcuts</DialogTitle>
            <DialogDescription>Single keys work when you aren’t typing in a field.</DialogDescription>
          </DialogHeader>
          <div className="space-y-4 text-sm">
            <div className="space-y-2">
              {[
                { keys: [MOD_KEY, 'K'], label: 'Open the command palette' },
                { keys: ['/'], label: 'Search' },
                { keys: ['?'], label: 'Show this list' },
              ].map((s) => (
                <div key={s.label} className="flex items-center justify-between">
                  <span className="text-muted-foreground">{s.label}</span>
                  <span className="flex gap-1">{s.keys.map((k) => <Kbd key={k}>{k}</Kbd>)}</span>
                </div>
              ))}
            </div>
            <div>
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Go to (press G, then the letter)</p>
              <div className="grid grid-cols-2 gap-x-6 gap-y-2">
                {PAGES.filter((p) => 'key' in p).map((p) => (
                  <div key={p.route} className="flex items-center justify-between gap-2">
                    <span className="truncate text-muted-foreground">{p.label}</span>
                    <span className="flex gap-1"><Kbd>G</Kbd><Kbd>{'key' in p ? p.key.toUpperCase() : ''}</Kbd></span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
