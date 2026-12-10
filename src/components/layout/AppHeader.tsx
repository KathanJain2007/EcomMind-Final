import { useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import {
  Bell, Calendar, ChevronDown, Menu, Play, Search, Store, User, Settings2, LogOut, Sparkles,
} from 'lucide-react'
import { useApp } from '@/store/AppContext'
import { cx, timeAgo, todayLabel } from '@/lib/format'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetTrigger } from '@/components/ui/sheet'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { SidebarContent } from './AppSidebar'
import { ThemeToggle } from '@/components/ThemeToggle'
import { MOD_KEY, openCommandPalette } from '@/lib/commandPalette'
import { CORE_AGENT } from '@/lib/agentRegistry'

const ROUTE_TITLES: Record<string, string> = {
  '/': 'Overview', '/inventory': 'Inventory', '/analytics': 'Sales Analytics', '/insights': 'AI Insights',
  '/selling': 'Selling & Marketplaces', '/festivals': 'Festival Intelligence',
  '/agents': 'Agent Marketplace', '/suppliers': 'Supplier Marketplace', '/negotiations': 'Negotiations',
  '/activity': 'Agent Activity', '/wallet': 'Wallet & Transactions', '/escrow': 'Escrow',
  '/settings': 'Settings', '/import': 'Import Data',
}

export function AppHeader() {
  const { agentStatus, demoLoaded, loadDemoBusiness, notifications, markNotificationsRead, auth, logout } = useApp()
  const [mobileOpen, setMobileOpen] = useState(false)
  const store = auth.storeName || 'My store'
  const navigate = useNavigate()
  const location = useLocation()
  const crumbs = ROUTE_TITLES[location.pathname] ?? (location.pathname.startsWith('/negotiations') ? 'Negotiations' : 'Overview')
  const unread = notifications.filter((n) => !n.read).length

  return (
    <header className="glass sticky top-3 z-20 mx-3 mt-3 flex h-16 items-center gap-2 rounded-2xl border px-3 md:mx-4 md:gap-3 md:px-5">
      {/* Mobile menu */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetTrigger asChild>
          <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation">
            <Menu className="h-5 w-5" />
          </Button>
        </SheetTrigger>
        <SheetContent side="left" className="w-72 border-sidebar-border bg-sidebar p-0">
          <SidebarContent onNavigate={() => setMobileOpen(false)} />
        </SheetContent>
      </Sheet>

      {/* Breadcrumb */}
      <nav aria-label="Breadcrumb" className="hidden items-center gap-1.5 text-sm text-muted-foreground md:flex">
        <span className="font-medium text-foreground">EcomMind</span>
        <span aria-hidden>/</span>
        <span>{crumbs}</span>
      </nav>

      {/* Search: opens the command palette */}
      <button
        type="button"
        onClick={openCommandPalette}
        aria-label="Search or jump to (command palette)"
        aria-keyshortcuts="Meta+K Control+K"
        className="mx-auto flex h-10 w-full min-w-0 max-w-md flex-1 items-center gap-2 rounded-xl border border-border bg-card px-3 text-left text-sm text-muted-foreground/80 transition-colors hover:border-brand/40 hover:text-muted-foreground focus-visible:border-brand/60 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-brand/20"
      >
        <Search className="h-4 w-4 shrink-0" aria-hidden />
        <span className="min-w-0 flex-1 truncate">Search or jump to…</span>
        <kbd className="hidden shrink-0 items-center gap-0.5 rounded border border-border bg-secondary px-1.5 py-0.5 font-mono text-[10px] font-medium text-muted-foreground sm:inline-flex">
          {MOD_KEY} K
        </kbd>
      </button>

      {/* AI status */}
      <div
        className={cx(
          'hidden items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium xl:flex',
          agentStatus === 'active' ? 'border-success/30 bg-success/10 text-success' : agentStatus === 'paused' ? 'border-danger/30 bg-danger/10 text-danger' : 'border-warning/30 bg-warning/10 text-warning',
        )}
        title={`EcomMind agent ${CORE_AGENT.id} is ${agentStatus}`}
      >
        <span className="relative flex h-2 w-2">
          {agentStatus === 'active' && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-success opacity-60" />}
          <span className={cx('relative inline-flex h-2 w-2 rounded-full', agentStatus === 'active' ? 'bg-success' : agentStatus === 'paused' ? 'bg-danger' : 'bg-warning')} />
        </span>
        {CORE_AGENT.id} {agentStatus === 'active' ? 'online' : agentStatus}
      </div>

      {/* Load demo */}
      <Button
        size="sm"
        onClick={() => loadDemoBusiness()}
        className={cx('hidden sm:inline-flex', demoLoaded ? 'border border-brand/40 bg-brand/10 text-brand-soft hover:bg-brand/20' : 'btn-glow border-0 text-white')}
      >
        {demoLoaded ? <Sparkles className="h-3.5 w-3.5" aria-hidden /> : <Play className="h-3.5 w-3.5" aria-hidden />}
        {demoLoaded ? 'Reload Demo' : 'Load Demo Business'}
      </Button>

      {/* Date */}
      <div className="hidden items-center gap-1.5 text-xs text-muted-foreground 2xl:flex">
        <Calendar className="h-3.5 w-3.5" aria-hidden />
        {todayLabel()}
      </div>

      {/* Store selector */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button className="hidden items-center gap-1.5 rounded-lg border border-border bg-card/70 px-2.5 py-1.5 text-xs font-medium transition-colors hover:bg-secondary md:flex" aria-label="Select store">
            <Store className="h-3.5 w-3.5 text-brand-soft" aria-hidden />
            <span className="max-w-[110px] truncate">{store}</span>
            <ChevronDown className="h-3 w-3 text-muted-foreground" aria-hidden />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          <DropdownMenuLabel>Your store</DropdownMenuLabel>
          <DropdownMenuItem className="gap-2">
            <span className="h-1.5 w-1.5 rounded-full bg-success" />
            {store}
            <span className="ml-auto text-[10px] text-muted-foreground">current</span>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => navigate('/settings')}>Business profile…</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      {/* Theme Switcher */}
      <ThemeToggle />

      {/* Notifications */}
      <DropdownMenu onOpenChange={(open) => { if (!open) markNotificationsRead() }}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" className="relative" aria-label={`Notifications${unread ? `, ${unread} unread` : ''}`}>
            <Bell className="h-4.5 w-4.5" />
            {unread > 0 && (
              <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[9px] font-bold text-white">{unread}</span>
            )}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-80">
          <DropdownMenuLabel className="flex items-center justify-between">
            Notifications
            {unread > 0 && <span className="text-[10px] font-normal text-muted-foreground">{unread} new</span>}
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          {notifications.length === 0 && (
            <div className="px-3 py-6 text-center text-xs text-muted-foreground">No notifications yet. Load the demo business to see agent alerts.</div>
          )}
          {notifications.slice(0, 6).map((n) => (
            <DropdownMenuItem key={n.id} onSelect={() => navigate(n.route)} className="flex cursor-pointer flex-col items-start gap-0.5 py-2.5">
              <div className="flex w-full items-center gap-2">
                <span className={cx('h-1.5 w-1.5 shrink-0 rounded-full', n.tone === 'warning' ? 'bg-warning' : n.tone === 'success' ? 'bg-success' : 'bg-brand')} />
                <span className="flex-1 truncate text-[13px] font-medium">{n.title}</span>
                <span className="text-[10px] text-muted-foreground">{timeAgo(n.time)}</span>
              </div>
              <span className="pl-3.5 text-xs text-muted-foreground line-clamp-2">{n.body}</span>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>

      {/* Profile */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-brand-soft to-brand text-xs font-bold text-white" aria-label="Profile menu">
            {(auth.sellerName || 'S').slice(0, 1).toUpperCase()}
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-52">
          <DropdownMenuLabel>
            <p className="text-sm font-medium">{auth.sellerName || 'Seller'}</p>
            <p className="text-xs font-normal text-muted-foreground">{auth.email}</p>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => navigate('/settings')}><User className="mr-2 h-4 w-4" /> Profile & mandate</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => navigate('/settings')}><Settings2 className="mr-2 h-4 w-4" /> Settings</DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={async () => { await logout(); navigate('/login') }} className="text-danger focus:text-danger">
            <LogOut className="mr-2 h-4 w-4" /> Log out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </header>
  )
}
