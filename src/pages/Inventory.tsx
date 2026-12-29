import { useEffect, useMemo, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { useNavigate, useSearchParams } from 'react-router'
import {
  ArrowDown, ArrowDownUp, ArrowUp, ArrowUpDown, Boxes, ClipboardList, CopyPlus, ImagePlus, PauseCircle, Trash2, Warehouse, Pencil, PlayCircle, Plus, Search, Upload, Download, Sparkles, X,
} from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { useApiQuery, useDataStore } from '@/store/DataStore'
import { api, ApiError, upload, type ApiBundle, type ApiForecast, type ApiProduct, type ApiReplenishment, type ApiStockByLocation } from '@/lib/api'
import { formatOptions, GST_RATES, HSN_OK, parseOptions, shrinkImage } from '@/lib/catalogue'
import { WhyPanel } from '@/components/why/WhyPanel'
import { Badge } from '@/components/ui/badge'
import { cx, downloadCSV, formatNum, formatPaise, shortDate } from '@/lib/format'
import { onHandText, withInboundText } from '@/lib/stock'
import { ChartEmpty, ChartSkeleton, EmptyState, PageHeader, PanelError, ProductIcon, StatusBadge, stockTone } from '@/components/common'
import { ForecastChart } from '@/components/ForecastChart'
import { BundleDialog } from '@/components/inventory/BundleDialog'
import { LocationsSheet } from '@/components/inventory/LocationsSheet'
import { VariantDialog } from '@/components/inventory/VariantDialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ReorderPlanSheet } from '@/components/inventory/ReorderPlan'
import { useReorderPlan } from '@/hooks/useReorderPlan'

const BASE_CATEGORIES = ['Electronics', 'Fitness', 'Accessories', 'Home & Kitchen', 'Fashion', 'Beauty']
type Product = ApiProduct
const formatINR = (paise: number) => formatPaise(paise)
const STATUSES = ['All', 'In Stock', 'Low Stock', 'Critical', 'Out of Stock', 'Paused']
const SEVERITY: Record<string, number> = { 'Out of Stock': 0, Critical: 1, 'Low Stock': 2, 'In Stock': 3, Paused: 4 }

type SortKey = 'name' | 'sku' | 'category' | 'price' | 'cost' | 'stock' | 'forecastDaily' | 'coverage' | 'status'
const COLUMNS: { key: SortKey; label: string }[] = [
  { key: 'name', label: 'Product' }, { key: 'sku', label: 'SKU' }, { key: 'category', label: 'Category' },
  { key: 'price', label: 'Selling price' }, { key: 'cost', label: 'Unit cost' }, { key: 'stock', label: 'Stock' },
  { key: 'forecastDaily', label: 'Expected sales' }, { key: 'coverage', label: 'Days of cover' }, { key: 'status', label: 'Status' },
]

// Biggest first for amounts; A–Z, soonest stock-out and most urgent status first otherwise.
const NUMERIC_DESC: SortKey[] = ['price', 'cost', 'stock', 'forecastDaily']

function sortValue(p: ApiProduct, key: SortKey): string | number {
  switch (key) {
    case 'coverage': return p.onHandCoverDays ?? Number.POSITIVE_INFINITY
    case 'status': return SEVERITY[p.status] ?? 9
    case 'name': case 'sku': case 'category': return p[key].toLowerCase()
    default: return p[key]
  }
}

const NEW_PRODUCT = { name: '', sku: '', category: 'Electronics', price: '', cost: '', stock: '', avgDaily: '', hsn: '', gst: '18' }

export default function Inventory() {
  const { demoLoaded, loadDemoBusiness } = useApp()
  const store = useDataStore()
  const productsQ = useApiQuery<{ products: ApiProduct[] }>('/api/products', ['products'])
  const [saving, setSaving] = useState(false)
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState(params.get('q') ?? '')
  const [category, setCategory] = useState('All')
  const [status, setStatus] = useState('All')
  const [selectedSku, setSelectedSku] = useState<string | null>(null)
  const [addOpen, setAddOpen] = useState(false)
  const [planOpen, setPlanOpen] = useState(false)
  const [bundleOpen, setBundleOpen] = useState(false)
  const [locationsOpen, setLocationsOpen] = useState(false)
  const [sort, setSort] = useState<{ key: SortKey; dir: 'asc' | 'desc' } | null>(null)
  const plan = useReorderPlan()
  const toReorder = plan.data?.totals.products ?? 0 // the panel's own count
  const [draft, setDraft] = useState(NEW_PRODUCT)
  const navigate = useNavigate()

  const allProducts = useMemo(() => productsQ.data?.products ?? [], [productsQ.data])
  const CATEGORIES = useMemo(() => ['All', ...new Set([...allProducts.map((p) => p.category), ...BASE_CATEGORIES])], [allProducts])

  const filtered = useMemo(() => {
    const rows = allProducts.filter((p) => {
      const q = search.trim().toLowerCase()
      if (q && !p.name.toLowerCase().includes(q) && !p.sku.toLowerCase().includes(q)) return false
      if (category !== 'All' && p.category !== category) return false
      if (status !== 'All' && p.status !== status) return false
      return true
    })
    if (!sort) return rows
    const dir = sort.dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      const x = sortValue(a, sort.key), y = sortValue(b, sort.key)
      return (x < y ? -1 : x > y ? 1 : 0) * dir
    })
  }, [allProducts, search, category, status, sort])
  const selected = allProducts.find((p) => p.sku === selectedSku) ?? null

  // Click: default direction, then reversed, then back to the original order.
  const toggleSort = (key: SortKey) => setSort((cur) => {
    const first = NUMERIC_DESC.includes(key) ? 'desc' : 'asc'
    if (!cur || cur.key !== key) return { key, dir: first }
    return cur.dir === first ? { key, dir: first === 'asc' ? 'desc' : 'asc' } : null
  })

  // Deep links (command palette, notifications): ?sku=EAR-001 opens the product,
  // ?new=1 the add dialog and ?plan=1 the reorder plan. Handled once, then dropped.
  useEffect(() => {
    const sku = params.get('sku'), wantsNew = params.get('new'), wantsPlan = params.get('plan')
    if (!sku && !wantsNew && !wantsPlan) return
    if (sku && !productsQ.data) return // wait for the catalogue
    if (sku) setSelectedSku(allProducts.some((p) => p.sku === sku.toUpperCase()) ? sku.toUpperCase() : null)
    if (wantsNew) setAddOpen(true)
    if (wantsPlan) setPlanOpen(true)
    const next = new URLSearchParams(params)
    next.delete('sku'); next.delete('new'); next.delete('plan')
    setParams(next, { replace: true })
  }, [params, setParams, productsQ.data, allProducts])

  const submitAdd = async () => {
    const price = Number(draft.price), cost = Number(draft.cost), stock = Number(draft.stock), avgDaily = Number(draft.avgDaily)
    if (!draft.name.trim() || !draft.sku.trim()) { toast.error('Name and SKU are required'); return }
    if (!(price > 0) || !(cost >= 0) || cost >= price) { toast.error('Enter a valid price and unit cost (cost must be below price)'); return }
    if (draft.stock === '' || !(stock >= 0) || !(avgDaily >= 0)) { toast.error('Enter a valid stock and average daily sales'); return }
    if (!HSN_OK.test(draft.hsn.trim())) { toast.error('An HSN code has 4, 6 or 8 digits'); return }
    if (allProducts.some((p) => p.sku.toLowerCase() === draft.sku.trim().toLowerCase())) { toast.error('A product with this SKU already exists'); return }
    setSaving(true)
    try {
      await api('/api/products', { body: {
        sku: draft.sku.trim(), name: draft.name.trim(), category: draft.category,
        price: Math.round(price * 100), cost: Math.round(cost * 100), stock: Math.round(stock), avgDailySales: avgDaily,
        hsnCode: draft.hsn.trim() || undefined, gstRate: Number(draft.gst),
      } })
      store.invalidate('products', 'analytics', 'activity')
      toast.success(`${draft.name} added to inventory`)
      setAddOpen(false)
      setDraft(NEW_PRODUCT)
    } catch (e) {
      toast.error('Couldn’t add product', { description: e instanceof ApiError ? e.message : undefined })
    } finally {
      setSaving(false)
    }
  }

  // Rendered in both branches: the empty catalogue's "Add product" button opens it too.
  const addDialog = (
    <Dialog open={addOpen} onOpenChange={setAddOpen}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-md">
        <DialogHeader><DialogTitle>Add product</DialogTitle></DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <div className="col-span-2 space-y-1.5">
            <Label htmlFor="np-name">Product name</Label>
            <Input id="np-name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Bluetooth Speaker" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="np-sku">SKU</Label>
            <Input id="np-sku" value={draft.sku} onChange={(e) => setDraft({ ...draft, sku: e.target.value })} placeholder="SPK-006" />
          </div>
          <div className="space-y-1.5">
            <Label>Category</Label>
            <Select value={draft.category} onValueChange={(v) => setDraft({ ...draft, category: v })}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>{CATEGORIES.filter((c) => c !== 'All').map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5"><Label htmlFor="np-price">Selling price (₹)</Label><Input id="np-price" type="number" min={0} value={draft.price} onChange={(e) => setDraft({ ...draft, price: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="np-cost">Unit cost (₹)</Label><Input id="np-cost" type="number" min={0} value={draft.cost} onChange={(e) => setDraft({ ...draft, cost: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="np-stock">Current stock</Label><Input id="np-stock" type="number" min={0} value={draft.stock} onChange={(e) => setDraft({ ...draft, stock: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="np-avg">Avg daily sales (optional)</Label><Input id="np-avg" type="number" min={0} value={draft.avgDaily} onChange={(e) => setDraft({ ...draft, avgDaily: e.target.value })} /></div>
          <div className="space-y-1.5"><Label htmlFor="np-hsn">HSN code (optional)</Label><Input id="np-hsn" inputMode="numeric" maxLength={8} value={draft.hsn} onChange={(e) => setDraft({ ...draft, hsn: e.target.value })} placeholder="8518" /></div>
          <GstSelect id="np-gst" value={draft.gst} onChange={(gst) => setDraft({ ...draft, gst })} />
          <p className="col-span-2 text-xs text-muted-foreground">New product with no sales yet? Leave average sales blank and the forecast starts from similar products in its category.</p>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setAddOpen(false)}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={submitAdd} disabled={saving}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Add product'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )

  if (!demoLoaded && productsQ.data && allProducts.length === 0) {
    return (
      <>
        <PageHeader title="Inventory Management" subtitle="Track stock, coverage and AI reorder signals across your catalogue." />
        <EmptyState title="No inventory yet" body="Load the demo business to explore a sample catalogue, or add your first product." action={<div className="flex gap-2"><Button className="btn-glow border-0 text-white" onClick={() => loadDemoBusiness()}>Load Demo Business</Button><Button variant="outline" onClick={() => setAddOpen(true)}>Add product</Button></div>} />
        {addDialog}
      </>
    )
  }

  return (
    <div>
      <PageHeader
        title="Inventory Management"
        subtitle={`${allProducts.length} products · ${formatINR(allProducts.filter((p) => p.kind !== 'bundle').reduce((s, p) => s + p.stock * p.cost, 0))} at cost`}
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => {
              downloadCSV('inventory_export.csv', ['SKU', 'Product', 'Category', 'Price', 'Cost', 'Stock', 'Expected sales per day', 'Days on hand', 'On the way', 'Days including on the way', 'Runs out', 'Status', 'HSN', 'GST %', 'Type', 'Variant group', 'Options'],
                allProducts.map((p) => [p.sku, p.name, p.category, p.price / 100, p.cost / 100, p.stock, p.forecastDaily, p.onHandCoverDays ?? '', p.inbound, p.coverDays ?? '', p.stockoutDate ?? '', p.status, p.hsnCode ?? '', p.gstRate, p.kind === 'bundle' ? 'Bundle' : 'Product', p.variantGroup ?? '', formatOptions(p.variantOptions)]))
              toast.success('Inventory exported as CSV')
            }}>
              <Download className="h-3.5 w-3.5" aria-hidden /> Export
            </Button>
            <Button variant="outline" size="sm" onClick={() => navigate('/import')}>
              <Upload className="h-3.5 w-3.5" aria-hidden /> Import CSV/Excel
            </Button>
            <Button variant="outline" size="sm" onClick={() => setPlanOpen(true)} className="border-brand/40 bg-brand/5 text-brand-soft hover:bg-brand/15">
              <ClipboardList className="h-3.5 w-3.5" aria-hidden /> Reorder plan
              {toReorder > 0 && <span className="tabular ml-0.5 rounded-full bg-danger px-1.5 text-[10px] font-bold leading-4 text-white">{toReorder}</span>}
            </Button>
            <Button variant="outline" size="sm" onClick={() => setLocationsOpen(true)}><Warehouse className="h-3.5 w-3.5" aria-hidden /> Locations</Button>
            <Button variant="outline" size="sm" onClick={() => setBundleOpen(true)} disabled={!allProducts.some((p) => p.kind !== 'bundle')}><Boxes className="h-3.5 w-3.5" aria-hidden /> New bundle</Button>
            <Button size="sm" className="btn-glow border-0 text-white" onClick={() => setAddOpen(true)}>
              <Plus className="h-3.5 w-3.5" aria-hidden /> Add product
            </Button>
          </>
        }
      />

      {/* Filters */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-52 flex-1 md:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={search}
            onChange={(e) => { setSearch(e.target.value); setParams(e.target.value ? { q: e.target.value } : {}, { replace: true }) }}
            placeholder="Search by name or SKU…"
            aria-label="Search products"
            className="pl-9"
          />
          {search && (
            <button className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground" onClick={() => { setSearch(''); setParams({}, { replace: true }) }} aria-label="Clear search">
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <Select value={category} onValueChange={setCategory}>
          <SelectTrigger className="w-44" aria-label="Filter by category"><SelectValue /></SelectTrigger>
          <SelectContent>{CATEGORIES.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
        </Select>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="w-40" aria-label="Filter by stock status"><SelectValue /></SelectTrigger>
          <SelectContent>{STATUSES.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent>
        </Select>
        {(category !== 'All' || status !== 'All' || search) && (
          <Button variant="ghost" size="sm" onClick={() => { setCategory('All'); setStatus('All'); setSearch(''); setParams({}, { replace: true }) }}>Reset</Button>
        )}
      </div>

      {/* Table */}
      <div className="card-surface overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow className="border-border hover:bg-transparent">
              {COLUMNS.map((c) => {
                const active = sort?.key === c.key
                const Icon = !active ? ArrowUpDown : sort.dir === 'asc' ? ArrowUp : ArrowDown
                return (
                  <TableHead key={c.key} aria-sort={active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'} className="whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() => toggleSort(c.key)}
                      className={cx('group inline-flex items-center gap-1 rounded text-[11px] font-semibold uppercase tracking-wide transition-colors hover:text-foreground', active ? 'text-foreground' : 'text-muted-foreground')}
                    >
                      {c.label}
                      <Icon className={cx('h-3 w-3', active ? 'opacity-100' : 'opacity-0 group-hover:opacity-60 group-focus-visible:opacity-60')} aria-hidden />
                    </button>
                  </TableHead>
                )
              })}
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((p) => {
              const st = p.status
              const cov = p.onHandCoverDays ?? 0
              return (
                <TableRow key={p.sku} className="cursor-pointer border-border hover:bg-accent/60" onClick={() => setSelectedSku(p.sku)}>
                  <TableCell>
                    <div className="flex items-center gap-2.5">
                      <ProductIcon icon={p.icon} image={p.imageUrl} />
                      <span className="font-medium whitespace-nowrap">{p.name}
                        {(p.kind === 'bundle' || p.variantOptions) && <span className="block text-[11px] font-normal text-muted-foreground">{p.kind === 'bundle' ? 'Bundle · stock follows its products' : formatOptions(p.variantOptions)}</span>}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-xs text-muted-foreground">{p.sku}</TableCell>
                  <TableCell><span className="inline-flex rounded-full bg-accent px-2.5 py-0.5 text-xs font-medium text-accent-foreground">{p.category}</span></TableCell>
                  <TableCell className="tabular">{formatINR(p.price)}</TableCell>
                  <TableCell className="tabular text-muted-foreground">{formatINR(p.cost)}</TableCell>
                  <TableCell className="tabular font-semibold">
                    <div className="flex items-center gap-2.5">
                      <span className="min-w-[2.25rem]">{formatNum(p.stock)}</span>
                      {/* Days on hand, on a 30-day scale. */}
                      <span className="h-1.5 w-14 overflow-hidden rounded-full bg-secondary" aria-hidden>
                        <span className={cx('block h-full rounded-full', st === 'In Stock' ? 'bg-[var(--chart-teal)]' : st === 'Low Stock' ? 'bg-[var(--chart-orange)]' : 'bg-[var(--chart-red)]')} style={{ width: `${Math.min(100, cov / 30 * 100)}%` }} />
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="tabular">{p.forecastDaily}/day</TableCell>
                  <TableCell className="tabular whitespace-nowrap">
                    {onHandText(p) ?? '—'}
                    {withInboundText(p) && <span className="block text-[11px] text-muted-foreground">{withInboundText(p)}</span>}
                    {st !== 'Paused' && p.stockoutDate && (
                      <span className={cx('block text-[11px]', st === 'Critical' || st === 'Out of Stock' ? 'text-danger' : 'text-muted-foreground')}>runs out around {shortDate(p.stockoutDate)}</span>
                    )}
                  </TableCell>
                  <TableCell><StatusBadge label={st} tone={stockTone(st)} pulse={st === 'Critical'} /></TableCell>
                </TableRow>
              )
            })}
            {productsQ.loading && (
              <TableRow className="hover:bg-transparent"><TableCell colSpan={9} className="py-12 text-center text-sm text-muted-foreground"><Loader2 className="mr-2 inline h-4 w-4 animate-spin" aria-hidden />Loading products…</TableCell></TableRow>
            )}
            {productsQ.error && (
              <TableRow className="hover:bg-transparent"><TableCell colSpan={9} className="py-6"><PanelError message={productsQ.error.message} onRetry={productsQ.reload} /></TableCell></TableRow>
            )}
            {!productsQ.loading && !productsQ.error && filtered.length === 0 && (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={9} className="py-12 text-center text-sm text-muted-foreground">
                  No products match these filters.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      <ProductDrawer product={selected} products={allProducts} onSelect={setSelectedSku} categories={CATEGORIES.filter((c) => c !== 'All')} onClose={() => setSelectedSku(null)} />
      <ReorderPlanSheet open={planOpen} onOpenChange={setPlanOpen} />
      <LocationsSheet open={locationsOpen} onOpenChange={setLocationsOpen} />
      <BundleDialog key={`bundle-${bundleOpen}`} products={allProducts} open={bundleOpen} onOpenChange={setBundleOpen} />

      {addDialog}
    </div>
  )
}

/* ------------------------------------------------------------------ */

interface Intelligence {
  product: ApiProduct
  forecast: ApiForecast
  pricing: { competitors: { channel: string; price: number }[]; suggestedPrice: number | null }
  replenishment: ApiReplenishment
}

function GstSelect({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>GST rate</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id}><SelectValue /></SelectTrigger>
        <SelectContent>{GST_RATES.map((r) => <SelectItem key={r} value={String(r)}>{r}%{r === 12 || r === 28 ? ' (before Sept 2025)' : ''}</SelectItem>)}</SelectContent>
      </Select>
    </div>
  )
}

function ProductDrawer({ product, products, onSelect, categories, onClose }: { product: Product | null; products: Product[]; onSelect: (sku: string) => void; categories: string[]; onClose: () => void }) {
  const navigate = useNavigate()
  const store = useDataStore()
  const intel = useApiQuery<Intelligence>(product ? `/api/products/${encodeURIComponent(product.sku)}/intelligence` : null, ['products', 'analytics', 'suppliers', 'escrow', 'mandate'])
  const [editOpen, setEditOpen] = useState(false)
  const [adjustOpen, setAdjustOpen] = useState(false)
  const [pausing, setPausing] = useState(false)
  const [variantOpen, setVariantOpen] = useState(false)
  const [contentsOpen, setContentsOpen] = useState(false)
  const [imageBusy, setImageBusy] = useState(false)
  const photoRef = useRef<HTMLInputElement>(null)
  const bundlesQ = useApiQuery<{ bundles: ApiBundle[] }>(product?.kind === 'bundle' ? '/api/bundles' : null, ['products'])

  if (!product) return <Sheet open={false} onOpenChange={onClose} />

  const togglePaused = async () => {
    setPausing(true)
    try {
      await api(`/api/products/${encodeURIComponent(product.sku)}`, { method: 'PATCH', body: { paused: !product.paused } })
      store.invalidate('products', 'analytics', 'activity', 'orders')
      toast.success(product.paused ? `${product.name} is selling again` : `${product.name} paused`, {
        description: product.paused ? 'Its listings take orders again.' : 'No channel takes orders for it until you resume it.',
      })
    } catch (e) {
      toast.error('Couldn’t update the product', { description: e instanceof ApiError ? e.message : undefined })
    } finally {
      setPausing(false)
    }
  }

  const changePhoto = async (file: File | null) => {
    setImageBusy(true)
    const path = `/api/products/${encodeURIComponent(product.sku)}/image`
    try {
      if (file) {
        let photo: Blob
        try { photo = await shrinkImage(file) } catch { toast.error('That file isn’t a picture we can read', { description: 'Use a PNG, JPEG or WebP photo.' }); return }
        await upload(path, photo, { method: 'PUT', name: file.name })
      } else await api(path, { method: 'DELETE' })
      store.invalidate('products')
      toast.success(file ? 'Photo saved' : 'Photo removed')
    } catch (e) {
      toast.error('Couldn’t update the photo', { description: e instanceof ApiError ? e.message : undefined })
    } finally {
      setImageBusy(false)
    }
  }

  const bundle = bundlesQ.data?.bundles.find((b) => b.sku === product.sku)
  const siblings = product.variantGroup ? products.filter((p) => p.variantGroup === product.variantGroup && p.sku !== product.sku) : []
  const st = product.status
  const f = intel.data?.forecast
  const competitors = intel.data?.pricing.competitors ?? []
  // The engine's view of every quote: chosen first, then the eligible ones by expected cost, expired last.
  const quotes = [...(intel.data?.replenishment.alternatives ?? [])]
    .sort((a, b) => Number(b.chosen) - Number(a.chosen) || Number(b.eligible) - Number(a.eligible) || a.expectedCost - b.expectedCost)

  return (
    <Sheet open={!!product} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto border-border bg-popover sm:max-w-xl">
        <SheetHeader className="pb-4">
          <div className="flex items-center gap-3 pr-8">
            <ProductIcon icon={product.icon} image={product.imageUrl} className="h-11 w-11" />
            <div>
              <SheetTitle className="text-lg">{product.name}</SheetTitle>
              <p className="text-xs text-muted-foreground"><span className="font-mono">{product.sku}</span> · {product.category}{product.variantOptions ? ` · ${formatOptions(product.variantOptions)}` : ''}</p>
            </div>
            <div className="ml-auto"><StatusBadge label={st} tone={stockTone(st)} pulse={st === 'Critical'} /></div>
          </div>
          <div className="flex flex-wrap gap-2 pt-3">
            <Button size="sm" variant="outline" onClick={() => setEditOpen(true)}><Pencil className="h-3.5 w-3.5" aria-hidden /> Edit details</Button>
            {product.kind === 'bundle'
              ? <Button size="sm" variant="outline" onClick={() => setContentsOpen(true)} disabled={!bundle}><Boxes className="h-3.5 w-3.5" aria-hidden /> Change contents</Button>
              : (
                <>
                  <Button size="sm" variant="outline" onClick={() => setAdjustOpen(true)}><ArrowDownUp className="h-3.5 w-3.5" aria-hidden /> Adjust stock</Button>
                  <Button size="sm" variant="outline" onClick={() => setVariantOpen(true)}><CopyPlus className="h-3.5 w-3.5" aria-hidden /> Add variant</Button>
                </>
              )}
            <Button size="sm" variant="outline" onClick={() => photoRef.current?.click()} disabled={imageBusy}>
              {imageBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <ImagePlus className="h-3.5 w-3.5" aria-hidden />} {product.imageUrl ? 'Change photo' : 'Add photo'}
            </Button>
            {product.imageUrl && <Button size="sm" variant="ghost" onClick={() => changePhoto(null)} disabled={imageBusy}><Trash2 className="h-3.5 w-3.5" aria-hidden /> Remove photo</Button>}
            <input ref={photoRef} type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" tabIndex={-1} aria-label="Product photo" onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void changePhoto(file) }} />
            <Button size="sm" variant="outline" onClick={togglePaused} disabled={pausing} className={product.paused ? 'border-success/40 text-success hover:bg-success/10' : 'border-warning/40 text-warning hover:bg-warning/10'}>
              {pausing ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : product.paused ? <PlayCircle className="h-3.5 w-3.5" aria-hidden /> : <PauseCircle className="h-3.5 w-3.5" aria-hidden />}
              {product.paused ? 'Resume selling' : 'Pause selling'}
            </Button>
          </div>
        </SheetHeader>

        <div className="space-y-5 px-4 pb-6">
          <div className="grid grid-cols-3 gap-3">
            {[
              { l: 'Selling price', v: formatINR(product.price) },
              { l: 'Unit cost', v: formatINR(product.cost) },
              { l: 'Gross margin', v: `${Math.round(product.marginPct ?? 0)}%` },
              { l: 'Stock on hand', v: formatNum(product.stock) },
              { l: 'Days on hand', v: product.onHandCoverDays == null ? '—' : `${product.onHandCoverDays} days`, d: withInboundText(product) },
              { l: 'Return rate', v: `${(product.returnRate * 100).toFixed(0)}%` },
              { l: 'GST rate', v: `${product.gstRate}%` },
              { l: 'HSN code', v: product.hsnCode ?? 'Not set' },
              { l: 'Packed parcel', v: product.weightG ? `${formatNum(product.weightG)} g` : 'Not set', d: product.lengthCm && product.widthCm && product.heightCm ? `${product.lengthCm} × ${product.widthCm} × ${product.heightCm} cm` : undefined },
              { l: 'Type', v: product.kind === 'bundle' ? 'Bundle' : product.variantGroup ? 'Variant' : 'Product' },
            ].map((s) => (
              <div key={s.l} className="rounded-lg border border-border bg-card/70 p-3">
                <p className="text-[10px] text-muted-foreground">{s.l}</p>
                <p className="tabular mt-0.5 text-sm font-semibold">{s.v}</p>
                {s.d && <p className="tabular text-[10px] text-muted-foreground">{s.d}</p>}
              </div>
            ))}
          </div>

          {bundle && (
            <div>
              <h3 className="mb-2 text-sm font-semibold">What’s inside</h3>
              <ul className="divide-y divide-border rounded-lg border border-border">
                {bundle.items.map((i) => (
                  <li key={i.sku} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <button type="button" className="min-w-0 truncate text-left font-medium hover:underline" onClick={() => onSelect(i.sku)}>{i.quantity} × {i.name}</button>
                    <span className="tabular shrink-0 text-xs text-muted-foreground">{formatNum(i.stock)} in stock · enough for {formatNum(i.makes)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {siblings.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-semibold">Other variants of {product.variantGroup}</h3>
              <ul className="divide-y divide-border rounded-lg border border-border">
                {siblings.map((v) => (
                  <li key={v.sku} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                    <button type="button" className="min-w-0 truncate text-left font-medium hover:underline" onClick={() => onSelect(v.sku)}>{formatOptions(v.variantOptions)}</button>
                    <span className="tabular shrink-0 text-xs text-muted-foreground">{formatNum(v.stock)} in stock · {formatINR(v.price)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold">Sales & forecast</h3>
              <span className="text-xs text-muted-foreground">{f?.confidencePct != null ? `${f.confidencePct}% backtest accuracy` : ''}</span>
            </div>
            <div className="h-44 rounded-lg border border-border bg-card/50 p-2">
              {intel.loading ? <ChartSkeleton /> : intel.error ? <PanelError message={intel.error.message} onRetry={intel.reload} />
                : !f?.series.length ? <ChartEmpty text="No sales history for this product yet." /> : <ForecastChart series={f.series} compact />}
            </div>
            {f && <p className="mt-2 text-xs text-muted-foreground">{f.basisNote}{f.festival && f.festival.extraUnits ? ` The next 30 days include ${f.festival.days} festival or sale days, about ${formatNum(Math.abs(f.festival.extraUnits))} ${f.festival.extraUnits < 0 ? 'fewer' : 'extra'} units.` : ''}</p>}
          </div>

          <div className="rounded-xl border border-brand/30 bg-brand/8 p-4">
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-brand-soft">
              <Sparkles className="h-4 w-4" aria-hidden /> EcomMind recommendation
            </div>
            <div className="grid grid-cols-3 gap-3 text-center">
              <div><p className="tabular text-lg font-semibold">{f ? f.demand7 : '—'}</p>{f && <p className="tabular text-[10px] text-muted-foreground">{f.range7.p10} to {f.range7.p90}</p>}<p className="text-[10px] text-muted-foreground">7-day demand</p></div>
              <div><p className="tabular text-lg font-semibold">{f ? f.demand30 : '—'}</p>{f && <p className="tabular text-[10px] text-muted-foreground">{f.range30.p10} to {f.range30.p90}</p>}<p className="text-[10px] text-muted-foreground">30-day demand</p></div>
              <div><p className="tabular text-lg font-semibold text-success">{product.kind === 'bundle' ? '—' : f ? f.reorderQty : '—'}</p><p className="text-[10px] text-muted-foreground">Recommended reorder</p></div>
            </div>
            {product.kind === 'bundle' ? <p className="mt-3 text-xs text-muted-foreground">You restock what’s inside, not the bundle. Its expected sales count towards its products’ reorder amounts.</p> : intel.data?.replenishment && (
              <>
                <p className="mt-3 text-xs leading-relaxed text-muted-foreground">{intel.data.replenishment.why.decision}</p>
                <WhyPanel why={intel.data.replenishment.why} className="mt-3 bg-card/60" />
              </>
            )}
          </div>

          {competitors.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-semibold">Market prices</h3>
              <div className="space-y-1.5">
                {competitors.map((c) => (
                  <div key={c.channel} className="flex items-center justify-between rounded-lg border border-border bg-card/60 px-3 py-2 text-sm">
                    <span className="text-muted-foreground">{c.channel}</span>
                    <span className={cx('tabular font-medium', c.price < product.price ? 'text-success' : 'text-foreground')}>{formatINR(c.price)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {product.kind !== 'bundle' && <div>
            <h3 className="mb-2 text-sm font-semibold">Supplier options</h3>
            {intel.data && quotes.length === 0 && <p className="rounded-lg border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">No supplier quotes on file for this SKU yet.</p>}
            <div className="space-y-2">
              {quotes.map((q) => (
                <div key={q.quoteId} className={cx('flex items-center justify-between gap-3 rounded-lg border bg-card/60 px-3 py-2.5', q.chosen ? 'border-brand/50' : 'border-border')}>
                  <div className="min-w-0">
                    <p className="flex flex-wrap items-center gap-1.5 text-sm font-medium">
                      {q.supplierShort}
                      {q.chosen && <Badge className="text-[10px]">Engine's pick</Badge>}
                      {q.expired && <Badge variant="destructive" className="text-[10px]">Expired</Badge>}
                      {!q.verified && <Badge variant="outline" className="border-warning/40 text-[10px] text-warning">Unverified</Badge>}
                    </p>
                    <p className="text-[11px] text-muted-foreground">
                      MOQ {formatNum(q.moq)} · {q.deliveryDays}d delivery{q.eligible && !q.arrivesInTime ? ' · arrives after you run out' : ''}
                      {!q.eligible && q.rejectedBecause.length > 0 && ` · ${q.rejectedBecause[0]}`}
                    </p>
                  </div>
                  <div className="shrink-0 text-right">
                    <p className="tabular text-sm font-semibold">{formatPaise(q.unitPrice)}/unit</p>
                    {!q.expired && (
                      <button className="text-[11px] font-medium text-brand-soft hover:underline" onClick={() => { onClose(); navigate(`/suppliers?rfq=${q.supplierId}&sku=${product.sku}`) }}>
                        Request quotation
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>}
        </div>
      </SheetContent>
      <EditProductDialog key={`edit-${product.sku}-${editOpen}`} product={product} categories={categories} open={editOpen} onOpenChange={setEditOpen} />
      <AdjustStockDialog key={`adjust-${product.sku}-${adjustOpen}`} product={product} open={adjustOpen} onOpenChange={setAdjustOpen} />
      <VariantDialog key={`variant-${product.sku}-${variantOpen}`} product={product} open={variantOpen} onOpenChange={setVariantOpen} />
      {bundle && <BundleDialog key={`contents-${product.sku}-${contentsOpen}`} products={products} bundle={bundle} open={contentsOpen} onOpenChange={setContentsOpen} />}
    </Sheet>
  )
}

/* ------------------------------------------------------------------ */

function EditProductDialog({ product, categories, open, onOpenChange }: { product: Product; categories: string[]; open: boolean; onOpenChange: (o: boolean) => void }) {
  const store = useDataStore()
  const [draft, setDraft] = useState({ name: product.name, category: product.category, cost: String(product.cost / 100), avgDaily: String(product.avgDailySales), hsn: product.hsnCode ?? '', gst: String(product.gstRate), group: product.variantGroup ?? '', options: formatOptions(product.variantOptions), weight: String(product.weightG ?? ''), length: String(product.lengthCm ?? ''), width: String(product.widthCm ?? ''), height: String(product.heightCm ?? '') })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const cost = Number(draft.cost), avg = Number(draft.avgDaily)
  const isBundle = product.kind === 'bundle'
  const options = parseOptions(draft.options)
  const problem = !draft.name.trim() ? 'Enter a product name.'
    : !draft.category.trim() ? 'Enter a category.'
    : !(cost >= 0) || draft.cost === '' ? 'Enter a valid unit cost.'
    : Math.round(cost * 100) >= product.price ? `Unit cost must be below the selling price (${formatINR(product.price)}).`
    : !(avg >= 0) || (avg === 0 && product.avgDailySales > 0) ? 'Average daily sales must be above 0.'
    : !HSN_OK.test(draft.hsn.trim()) ? 'An HSN code has 4, 6 or 8 digits.'
    : !/^\d{0,5}$|^100000$/.test(draft.weight.trim()) ? 'Enter the packed weight in whole grams, up to 100 kg.'
    : [draft.length, draft.width, draft.height].some((x) => !/^\d{0,3}$/.test(x.trim()) || Number(x) > 300) ? 'Enter the packed size in whole centimetres, up to 300.'
    : draft.group.trim() && (!options || !Object.keys(options).length) ? 'Write variant options like “Size: L, Colour: Black”.' : null
  const margin = product.price ? ((product.price - Math.round(cost * 100)) / product.price) * 100 : 0

  const save = async () => {
    if (problem) { setError(problem); return }
    setSaving(true)
    setError(null)
    try {
      await api(`/api/products/${encodeURIComponent(product.sku)}`, { method: 'PATCH', body: {
        name: draft.name.trim(), category: draft.category.trim(), cost: isBundle ? undefined : Math.round(cost * 100), avgDailySales: avg > 0 ? avg : undefined,
        hsnCode: draft.hsn.trim(), gstRate: Number(draft.gst),
        weightG: Number(draft.weight), lengthCm: Number(draft.length), widthCm: Number(draft.width), heightCm: Number(draft.height),
        variantGroup: isBundle ? undefined : draft.group.trim(), variantOptions: draft.group.trim() && !isBundle ? options : undefined,
      } })
      store.invalidate('products', 'analytics', 'activity', 'orders')
      toast.success('Product updated', { description: `${draft.name.trim()} (${product.sku})` })
      onOpenChange(false)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Couldn’t save the changes. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-md">
        <DialogHeader><DialogTitle>Edit {product.sku}</DialogTitle></DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <div className="col-span-2 space-y-1.5">
            <Label htmlFor="ep-name">Product name</Label>
            <Input id="ep-name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} maxLength={160} />
          </div>
          <div className="col-span-2 space-y-1.5">
            <Label htmlFor="ep-cat">Category</Label>
            <Input id="ep-cat" list="ep-categories" value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} maxLength={80} />
            <datalist id="ep-categories">{categories.map((c) => <option key={c} value={c} />)}</datalist>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ep-cost">Unit cost (₹)</Label>
            <Input id="ep-cost" type="number" min={0} step="0.01" disabled={isBundle} value={draft.cost} onChange={(e) => setDraft({ ...draft, cost: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ep-avg">Avg daily sales</Label>
            <Input id="ep-avg" type="number" min={0} step="0.1" value={draft.avgDaily} onChange={(e) => setDraft({ ...draft, avgDaily: e.target.value })} />
            <p className="text-[11px] text-muted-foreground">Used to forecast until the product has 4 weeks of sales.</p>
          </div>
          <div className="space-y-1.5"><Label htmlFor="ep-hsn">HSN code</Label><Input id="ep-hsn" inputMode="numeric" maxLength={8} value={draft.hsn} onChange={(e) => setDraft({ ...draft, hsn: e.target.value })} placeholder="4, 6 or 8 digits" /></div>
          <GstSelect id="ep-gst" value={draft.gst} onChange={(gst) => setDraft({ ...draft, gst })} />
          <fieldset className="col-span-2 grid grid-cols-4 gap-2">
            <legend className="mb-1.5 text-sm font-medium">Packed for a courier (optional)</legend>
            {([['weight', 'Weight (g)'], ['length', 'Length (cm)'], ['width', 'Width (cm)'], ['height', 'Height (cm)']] as const).map(([k, label]) => (
              <div key={k} className="space-y-1"><Label htmlFor={`ep-${k}`} className="text-[11px] font-normal text-muted-foreground">{label}</Label><Input id={`ep-${k}`} inputMode="numeric" maxLength={6} value={draft[k]} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} /></div>
            ))}
          </fieldset>
          {!isBundle && (
            <>
              <div className="space-y-1.5"><Label htmlFor="ep-group">Variant group</Label><Input id="ep-group" value={draft.group} maxLength={80} onChange={(e) => setDraft({ ...draft, group: e.target.value })} placeholder="None" /></div>
              <div className="space-y-1.5"><Label htmlFor="ep-options">Options</Label><Input id="ep-options" value={draft.options} disabled={!draft.group.trim()} onChange={(e) => setDraft({ ...draft, options: e.target.value })} placeholder="Size: L, Colour: Black" /></div>
            </>
          )}
          <p className="col-span-2 text-xs text-muted-foreground">
            {isBundle && 'A bundle’s cost is the sum of what’s inside. '}Selling at {formatINR(product.price)} · gross margin {Number.isFinite(margin) ? `${margin.toFixed(1)}%` : '—'}.
            Change the price from Selling → Reprice, where your margin and repricing limits are checked.
          </p>
          {error && <p className="col-span-2 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger" role="alert">{error}</p>}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={save} disabled={saving}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Save changes'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const ADJUST_REASONS = ['Stock count correction', 'Damaged or expired', 'Received outside EcomMind', 'Returned to supplier']

function AdjustStockDialog({ product, open, onOpenChange }: { product: Product; open: boolean; onOpenChange: (o: boolean) => void }) {
  const store = useDataStore()
  const locationsQ = useApiQuery<ApiStockByLocation>(open ? '/api/stock-locations' : null, ['products', 'orders'])
  const [location, setLocation] = useState('main')
  const [direction, setDirection] = useState<'add' | 'remove'>('add')
  const [qty, setQty] = useState('')
  const [reason, setReason] = useState(ADJUST_REASONS[0])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const n = Number(qty)
  const locations = locationsQ.data?.locations ?? []
  const locationId = location === 'main' ? null : Number(location)
  const here = locationsQ.data?.products.find((p) => p.sku === product.sku)?.byLocation.find((l) => l.locationId === locationId)?.quantity ?? product.stock
  const delta = direction === 'add' ? n : -n
  const valid = Number.isInteger(n) && n > 0 && (direction === 'add' || n <= here) && reason.trim().length >= 3

  const save = async () => {
    if (!valid) {
      setError(direction === 'remove' && n > here ? `Only ${here} units are ${locations.length > 1 ? 'at this location' : 'in stock'}.` : 'Enter a whole number of units and a reason.')
      return
    }
    setSaving(true)
    setError(null)
    try {
      const res = await api<{ stock: number }>(`/api/products/${encodeURIComponent(product.sku)}/stock-adjustments`, { body: { delta, reason: reason.trim(), locationId } })
      store.invalidate('products', 'analytics', 'activity', 'orders')
      toast.success('Stock updated', { description: `${product.name}: ${delta > 0 ? '+' : ''}${delta} → ${formatNum(res.stock)} units` })
      onOpenChange(false)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Couldn’t adjust the stock. Try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-sm">
        <DialogHeader><DialogTitle>Adjust stock · {product.name}</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-1 rounded-lg bg-secondary p-1" role="radiogroup" aria-label="Add or remove stock">
            {(['add', 'remove'] as const).map((d) => (
              <button key={d} type="button" role="radio" aria-checked={direction === d} onClick={() => setDirection(d)}
                className={cx('rounded-md px-3 py-1.5 text-xs font-medium transition-colors', direction === d ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}>
                {d === 'add' ? 'Add units' : 'Remove units'}
              </button>
            ))}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="as-qty">Units</Label>
            <Input id="as-qty" type="number" min={1} step={1} value={qty} onChange={(e) => setQty(e.target.value)} placeholder="e.g. 25" autoFocus />
          </div>
          {locations.length > 1 && (
            <div className="space-y-1.5">
              <Label htmlFor="as-loc">Location</Label>
              <Select value={location} onValueChange={setLocation}>
                <SelectTrigger id="as-loc"><SelectValue /></SelectTrigger>
                <SelectContent>{locations.map((l) => <SelectItem key={l.id ?? 'main'} value={l.id === null ? 'main' : String(l.id)}>{l.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="as-reason">Reason</Label>
            <Input id="as-reason" list="as-reasons" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />
            <datalist id="as-reasons">{ADJUST_REASONS.map((r) => <option key={r} value={r} />)}</datalist>
          </div>
          <p className="text-xs text-muted-foreground">
            {formatNum(product.stock)} in stock now{locations.length > 1 ? ` across all locations (${formatNum(here)} here)` : ''}{n > 0 && Number.isInteger(n) ? ` → ${formatNum(Math.max(0, product.stock + delta))} after this change` : ''}. Recorded in Stock Movements and the activity log.
          </p>
          {error && <p className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger" role="alert">{error}</p>}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={save} disabled={saving}>{saving ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Save adjustment'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
