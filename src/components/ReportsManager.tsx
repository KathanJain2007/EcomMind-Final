import { useMemo, useState } from 'react'
import {
  Activity, BarChart3, Clock, Download, FileSpreadsheet, FileText,
  Handshake, Package, Search, Tag, Wallet,
} from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import type { ApiSupplierPerformance, MetricWindow } from '@/lib/api'
import { useApiQuery } from '@/store/DataStore'
import { cx, formatINR, formatNum, formatDate, formatDateTime, formatPaise } from '@/lib/format'
import { downloadCSV, downloadXLSX, exportToPDF, type PDFSummaryCard } from '@/lib/export'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'

export type ReportCategory = 'sales' | 'inventory' | 'activity' | 'financial' | 'supplier' | 'pricing'

interface ReportMeta {
  id: ReportCategory
  title: string
  subtitle: string
  icon: typeof FileText
  description: string
}

const CATEGORIES: ReportMeta[] = [
  {
    id: 'sales',
    title: 'Sales Performance Report',
    subtitle: 'Revenue, orders, product-level & marketplace breakdown',
    icon: BarChart3,
    description: 'Comprehensive sales metrics, daily trends, channel distributions, and top-selling products.',
  },
  {
    id: 'inventory',
    title: 'Inventory & Stock Valuation Report',
    subtitle: 'Stock levels, stockouts, coverage & valuation',
    icon: Package,
    description: 'Real-time stock valuation, days of coverage, reorder thresholds, and overstocked inventory alerts.',
  },
  {
    id: 'activity',
    title: 'Agent Activity & Operations Report',
    subtitle: 'AI decisions, negotiations, operations & API costs',
    icon: Activity,
    description: 'Audit log of all AI agent actions, negotiation rounds, financial transactions, and micro-payment spends.',
  },
  {
    id: 'financial',
    title: 'Financial Profit & Cost Analysis',
    subtitle: 'Revenues, commissions, shipping, taxes & net margins',
    icon: Wallet,
    description: 'P&L breakdown including marketplace fees, logistics charges, packaging expenses, and contribution margins.',
  },
  {
    id: 'supplier',
    title: 'Supplier Performance & Procurement Report',
    subtitle: 'Purchases, quoted vs negotiated prices & delivery SLAs',
    icon: Handshake,
    description: 'Historical supplier orders, on-time delivery rates, quality ratings, and negotiated savings.',
  },
  {
    id: 'pricing',
    title: 'AI Dynamic Pricing & Safeguards Report',
    subtitle: 'Price changes, AI rationale, margin floors & discount tracking',
    icon: Tag,
    description: 'Historical repricing actions, competitor benchmarks, discount ceilings, and financial impact audits.',
  },
]

const RANGES = [
  { label: 'Last 7 Days', days: 7 },
  { label: 'Last 30 Days', days: 30 },
  { label: 'Last 90 Days', days: 90 },
]

interface SalesReport {
  window: MetricWindow
  totals: { revenue: number; orders: number; units: number; avgOrderValue: number }
  rows: { date: string; sku: string; name: string; category: string; units: number; orders: number; revenue: number; channelSplit: string }[]
}
interface FinancialReport {
  window: MetricWindow
  lines: Record<'revenue' | 'gst' | 'commission' | 'fixedFees' | 'shipping' | 'packaging' | 'returns' | 'cogs' | 'grossProfit' | 'netProfit', number>
  netMarginPct: number | null
  method: string
}
interface InventoryReport {
  rows: { sku: string; name: string; category: string; stock: number; inbound: number; unitCost: number; price: number; valuation: number
    onHandCoverDays: number | null; coverDays: number | null; urgency: 'now' | 'soon' | 'ok'; status: string; reorderPoint: number; recommendation: string }[]
}
interface ReportData {
  headers: string[]
  rows: Array<Array<string | number>>
  summaryCards: PDFSummaryCard[]
  note?: string
  totalRevenue?: number
  totalOrders?: number
  totalUnits?: number
  stockValuation?: number
  profitEstimate?: number
}
const EMPTY: ReportData = { headers: [], rows: [], summaryCards: [] }

export function ReportsManager() {
  const {
    auth, activity, catalog,
    priceHistory,
    reportHistory, saveGeneratedReport,
  } = useApp()

  const [category, setCategory] = useState<ReportCategory>('sales')
  const [days, setDays] = useState(30)
  const [productFilter, setProductFilter] = useState('All')
  const [supplierFilter, setSupplierFilter] = useState('All')
  const [search, setSearch] = useState('')

  const allProducts = catalog
  const productParam = productFilter !== 'All' ? `&sku=${encodeURIComponent(productFilter)}` : ''
  // Every report reads stored records through the same server metrics as Overview and Sales Analytics.
  const salesQ = useApiQuery<SalesReport>(category === 'sales' ? `/api/reports/sales?days=${days}${productParam}` : null, ['analytics', 'products', 'orders'])
  const finQ = useApiQuery<FinancialReport>(category === 'financial' ? `/api/reports/financial?days=${days}` : null, ['analytics', 'products', 'orders'])
  const invQ = useApiQuery<InventoryReport>(category === 'inventory' ? '/api/reports/inventory' : null, ['products', 'escrow', 'suppliers'])
  const supQ = useApiQuery<ApiSupplierPerformance>('/api/suppliers/performance', ['escrow', 'negotiations', 'suppliers'])
  const loading = (category === 'sales' && salesQ.loading && !salesQ.data) || (category === 'financial' && finQ.loading && !finQ.data)
    || (category === 'inventory' && invQ.loading && !invQ.data) || (category === 'supplier' && supQ.loading && !supQ.data)

  const reportData = useMemo<ReportData>(() => {
    switch (category) {
      case 'sales': {
        const r = salesQ.data
        if (!r) return EMPTY
        const t = r.totals
        const headers = ['Date', 'SKU', 'Product Name', 'Category', 'Orders', 'Units Sold', 'Avg Price', 'Total Revenue (INR)', 'Channel Split']
        const rows = r.rows.map((x) => [x.date, x.sku, x.name, x.category, x.orders, x.units,
          formatPaise(x.units ? Math.round(x.revenue / x.units) : 0), formatPaise(x.revenue), x.channelSplit])
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Total Revenue', value: formatPaise(t.revenue) },
          { label: 'Total Orders', value: formatNum(t.orders) },
          { label: 'Units Sold', value: formatNum(t.units) },
          { label: 'Avg Order Value', value: formatPaise(t.avgOrderValue) },
        ]
        return { headers, rows, summaryCards, note: r.window.label, totalRevenue: t.revenue / 100, totalOrders: t.orders, totalUnits: t.units }
      }

      case 'inventory': {
        const r = invQ.data
        if (!r) return EMPTY
        const items = r.rows.filter((p) => productFilter === 'All' || p.sku === productFilter)
        const valuation = items.reduce((a, p) => a + p.valuation, 0)
        const headers = ['SKU', 'Product Name', 'Category', 'Stock Units', 'Inbound', 'Unit Cost', 'Selling Price', 'Total Valuation (Cost)', 'Days on Hand', 'Days incl. Inbound', 'Reorder Point', 'Status', 'Recommendation']
        const rows = items.map((p) => [p.sku, p.name, p.category, p.stock, p.inbound, formatPaise(p.unitCost), formatPaise(p.price),
          formatPaise(p.valuation), p.onHandCoverDays ?? '—', p.coverDays ?? '—', p.reorderPoint, p.status, p.recommendation])
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Total Stock Valuation', value: formatPaise(valuation) },
          { label: 'Total Units in Stock', value: formatNum(items.reduce((a, p) => a + p.stock, 0)) },
          { label: 'Active SKUs', value: String(items.length) },
          { label: 'At Reorder Point', value: String(items.filter((p) => p.urgency === 'now').length) },
        ]
        return { headers, rows, summaryCards, note: 'Stock as of now. Cover and reorder points come from the replenishment engine.', stockValuation: valuation / 100 }
      }

      case 'activity': {
        const filtered = activity.filter((a) => productFilter === 'All' || !a.product || a.product.includes(productFilter))
        const totalSpend = filtered.reduce((acc, a) => acc + (a.amount || 0), 0)
        const successCount = filtered.filter((a) => a.status === 'success').length
        const agents = new Set(filtered.map((a) => a.agent)).size
        const headers = ['Event ID', 'Timestamp', 'Agent Responsible', 'Action Description', 'Product / Context', 'Amount (INR)', 'Execution Status', 'Details']
        const rows = filtered.map((a) => [a.id, formatDateTime(a.time), a.agent, a.action, a.product || '—',
          typeof a.amount === 'number' ? formatINR(a.amount) : '—', a.status.toUpperCase(), a.detail || '—'])
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Recorded Operations', value: String(filtered.length) },
          { label: 'Successful Executions', value: `${successCount} (${Math.round((successCount / (filtered.length || 1)) * 100)}%)` },
          { label: 'Financial Impact / Spend', value: formatINR(totalSpend) },
          { label: 'Agents in This Log', value: String(agents) },
        ]
        return { headers, rows, summaryCards, note: 'The latest 200 events in your activity log.' }
      }

      case 'financial': {
        const r = finQ.data
        if (!r) return EMPTY
        const l = r.lines
        const pct = (v: number) => (l.revenue ? `${((v / l.revenue) * 100).toFixed(1)}%` : '—')
        const headers = ['P&L Line Item', 'Category / Driver', 'Amount (INR)', '% of Revenue', 'Notes']
        const rows: Array<Array<string | number>> = [
          ['Gross Sales Revenue', 'Operating Inflow', formatPaise(l.revenue), '100.0%', 'From your sales records, GST included'],
          ['GST collected', 'Tax', `-${formatPaise(l.gst)}`, pct(l.gst), '18% taken out of the selling price'],
          ['Cost of Goods Sold (COGS)', 'Procurement Expense', `-${formatPaise(l.cogs)}`, pct(l.cogs), 'Units sold × current unit cost'],
          ['Gross Profit', 'Operating Margin', formatPaise(l.grossProfit), pct(l.grossProfit), 'Revenue minus COGS'],
          ['Marketplace Commissions', 'Channel Fees', `-${formatPaise(l.commission)}`, pct(l.commission), 'Each channel\'s commission %'],
          ['Marketplace Fixed Fees', 'Channel Fees', `-${formatPaise(l.fixedFees)}`, pct(l.fixedFees), 'Each channel\'s fee per order'],
          ['Shipping', 'Fulfilment', `-${formatPaise(l.shipping)}`, pct(l.shipping), 'Each channel\'s shipping rate per unit'],
          ['Packaging', 'Fulfilment', `-${formatPaise(l.packaging)}`, pct(l.packaging), '₹15 per unit'],
          ['Expected Returns', 'Reverse Logistics', `-${formatPaise(l.returns)}`, pct(l.returns), 'Return rate × (refunded margin + shipping back)'],
          ['Net Profit', 'Bottom Line', formatPaise(l.netProfit), `${r.netMarginPct ?? 0}%`, 'Before overheads and income tax'],
        ]
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Gross Revenue', value: formatPaise(l.revenue) },
          { label: 'Gross Profit', value: formatPaise(l.grossProfit) },
          { label: 'Net Profit', value: formatPaise(l.netProfit) },
          { label: 'Net Margin', value: `${r.netMarginPct ?? 0}%` },
        ]
        return { headers, rows, summaryCards, note: `${r.window.label} ${r.method}`, totalRevenue: l.revenue / 100, profitEstimate: l.netProfit / 100 }
      }

      case 'supplier': {
        const r = supQ.data
        if (!r) return EMPTY
        const pos = r.purchaseOrders.filter((p) => (supplierFilter === 'All' || p.supplierId === supplierFilter) && (productFilter === 'All' || p.sku === productFilter))
        const spent = pos.filter((p) => !['cancelled', 'refunded'].includes(p.status))
        const headers = ['Escrow', 'Date', 'Supplier Name', 'SKU', 'Product', 'Units', 'First Quote (INR)', 'Agreed (INR)', 'Total', 'Status', 'Savings']
        const rows = pos.map((p) => [p.id, formatDate(p.orderDate), p.supplierName, p.sku, p.productName, p.quantity,
          formatPaise(p.quotedPrice), formatPaise(p.finalPrice), formatPaise(p.total), p.statusLabel, p.savings > 0 ? `+${formatPaise(p.savings)}` : '—'])
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Total Purchases', value: formatPaise(spent.reduce((a, p) => a + p.total, 0)) },
          { label: 'Units Procured', value: formatNum(spent.reduce((a, p) => a + p.quantity, 0)) },
          { label: 'Negotiated Savings', value: formatPaise(pos.reduce((a, p) => a + p.savings, 0)) },
          { label: 'Suppliers Used', value: String(new Set(pos.map((p) => p.supplierId)).size) },
        ]
        return { headers, rows, summaryCards, note: 'Purchase orders from your escrow ledger.' }
      }

      case 'pricing': {
        const filtered = priceHistory.filter((p) => productFilter === 'All' || p.sku === productFilter)
        const avg = filtered.length ? filtered.reduce((a, p) => a + Math.abs(p.pctChange), 0) / filtered.length : 0
        const within = filtered.filter((p) => p.safeguardsChecked.minMarginMet && p.safeguardsChecked.maxChangeMet && p.safeguardsChecked.maxDiscountMet).length
        const headers = ['Change ID', 'Timestamp', 'SKU', 'Product Name', 'Previous Price', 'New Price', 'Change %', 'Responsible Agent', 'Reason', 'Impact Expectation']
        const rows = filtered.map((p) => [p.id, formatDate(p.timestamp), p.sku, p.productName, formatINR(p.oldPrice), formatINR(p.newPrice),
          `${p.pctChange >= 0 ? '+' : ''}${p.pctChange}%`, p.agentResponsible, p.reason, p.expectedProfitImpact])
        const summaryCards: PDFSummaryCard[] = [
          { label: 'Repricing Events', value: String(filtered.length) },
          { label: 'Within All Guardrails', value: filtered.length ? `${within} of ${filtered.length}` : '—' },
          { label: 'Avg Price Adjustment', value: filtered.length ? `±${avg.toFixed(1)}%` : '—' },
          { label: 'Approved Outside Mandate', value: String(filtered.length - within) },
        ]
        return { headers, rows, summaryCards, note: 'Every applied price change, from your price history.' }
      }
    }
  }, [category, productFilter, supplierFilter, activity, priceHistory, salesQ.data, finQ.data, invQ.data, supQ.data])

  // Filtered rows by search text
  const displayedRows = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return reportData.rows
    return reportData.rows.filter((row) =>
      row.some((cell) => String(cell).toLowerCase().includes(q))
    )
  }, [reportData.rows, search])

  const currentMeta = CATEGORIES.find((c) => c.id === category)!

  // Export handlers
  const handleExportCSV = () => {
    const filename = `ecommind_${category}_report_${days}d.csv`
    downloadCSV(filename, reportData.headers, reportData.rows)
    saveGeneratedReport({
      category,
      title: `${currentMeta.title} (${days} Days)`,
      format: 'csv',
      dateRangeDays: days,
      rowCount: reportData.rows.length,
      filters: { product: productFilter, supplier: supplierFilter },
      summaryMetrics: {
        totalRevenue: 'totalRevenue' in reportData ? Number(reportData.totalRevenue) : undefined,
        totalOrders: 'totalOrders' in reportData ? Number(reportData.totalOrders) : undefined,
        stockValuation: 'stockValuation' in reportData ? Number(reportData.stockValuation) : undefined,
        profitEstimate: 'profitEstimate' in reportData ? Number(reportData.profitEstimate) : undefined,
      },
      fileName: filename,
    })
    toast.success('Report downloaded as CSV', { description: `${reportData.rows.length} rows exported.` })
  }

  const handleExportXLSX = async () => {
    const filename = `ecommind_${category}_report_${days}d.xlsx`
    try {
      await downloadXLSX(filename, currentMeta.title.slice(0, 30), reportData.headers, reportData.rows)
    } catch {
      toast.error('Couldn’t create the Excel file', { description: 'Try again, or download the report as CSV.' })
      return
    }
    saveGeneratedReport({
      category,
      title: `${currentMeta.title} (${days} Days)`,
      format: 'xlsx',
      dateRangeDays: days,
      rowCount: reportData.rows.length,
      filters: { product: productFilter, supplier: supplierFilter },
      summaryMetrics: {
        totalRevenue: 'totalRevenue' in reportData ? Number(reportData.totalRevenue) : undefined,
        totalOrders: 'totalOrders' in reportData ? Number(reportData.totalOrders) : undefined,
        stockValuation: 'stockValuation' in reportData ? Number(reportData.stockValuation) : undefined,
        profitEstimate: 'profitEstimate' in reportData ? Number(reportData.profitEstimate) : undefined,
      },
      fileName: filename,
    })
    toast.success('Report downloaded as Excel (.xlsx)', { description: `${reportData.rows.length} rows exported.` })
  }

  const handleExportPDF = () => {
    const filename = `ecommind_${category}_report_${days}d.pdf`
    exportToPDF(
      currentMeta.title,
      `${currentMeta.subtitle} · Timeframe: Last ${days} Days`,
      reportData.headers,
      reportData.rows.slice(0, 80), // first 80 rows for print legibility
      reportData.summaryCards,
      {
        storeName: auth.storeName || 'UrbanNest Living',
        gstin: auth.gstin || 'Not provided',
        sellerName: auth.sellerName || 'Aarav Sharma',
      }
    )
    saveGeneratedReport({
      category,
      title: `${currentMeta.title} (${days} Days)`,
      format: 'pdf',
      dateRangeDays: days,
      rowCount: reportData.rows.length,
      filters: { product: productFilter, supplier: supplierFilter },
      summaryMetrics: {
        totalRevenue: 'totalRevenue' in reportData ? Number(reportData.totalRevenue) : undefined,
        totalOrders: 'totalOrders' in reportData ? Number(reportData.totalOrders) : undefined,
        stockValuation: 'stockValuation' in reportData ? Number(reportData.stockValuation) : undefined,
        profitEstimate: 'profitEstimate' in reportData ? Number(reportData.profitEstimate) : undefined,
      },
      fileName: filename,
    })
    toast.success('PDF preview generated', { description: 'Opening printable statement window.' })
  }

  return (
    <div className="space-y-6">
      {/* Category selector grid */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        {CATEGORIES.map((cat) => {
          const Icon = cat.icon
          const isSelected = category === cat.id
          return (
            <button
              key={cat.id}
              onClick={() => {
                setCategory(cat.id)
                setSearch('')
              }}
              className={cx(
                'flex flex-col items-start rounded-xl border p-3.5 text-left transition-all duration-150',
                isSelected
                  ? 'border-brand bg-brand/10 shadow-sm'
                  : 'border-border bg-card/60 hover:border-brand/40 hover:bg-secondary/40'
              )}
            >
              <div
                className={cx(
                  'mb-2 flex h-8 w-8 items-center justify-center rounded-lg',
                  isSelected ? 'bg-brand text-white' : 'bg-secondary text-brand-soft'
                )}
              >
                <Icon className="h-4 w-4" aria-hidden />
              </div>
              <p className={cx('text-xs font-semibold', isSelected ? 'text-foreground' : 'text-muted-foreground')}>
                {cat.title.replace(' Report', '')}
              </p>
              <p className="mt-0.5 line-clamp-1 text-[10px] text-muted-foreground/80">{cat.subtitle}</p>
            </button>
          )
        })}
      </div>

      {/* Control bar: Range, Filters, Search & Exports */}
      <Card className="card-surface">
        <CardContent className="space-y-4 p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
            <div>
              <div className="flex items-center gap-2">
                <span className="flex h-2 w-2 rounded-full bg-success" />
                <h3 className="text-base font-semibold text-foreground">{currentMeta.title}</h3>
                <Badge variant="outline" className="text-[10px]">Live Database Query</Badge>
              </div>
              <p className="text-xs text-muted-foreground">{currentMeta.description}</p>
            </div>

            {/* Export buttons */}
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={handleExportCSV} className="gap-1.5 text-xs">
                <Download className="h-3.5 w-3.5" /> CSV
              </Button>
              <Button variant="outline" size="sm" onClick={handleExportXLSX} className="gap-1.5 text-xs">
                <FileSpreadsheet className="h-3.5 w-3.5 text-success" /> Excel XLSX
              </Button>
              <Button size="sm" onClick={handleExportPDF} className="btn-glow gap-1.5 border-0 text-xs text-white">
                <FileText className="h-3.5 w-3.5" /> Export PDF
              </Button>
            </div>
          </div>

          {/* Filter controls */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {/* Date range */}
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">Date Range</Label>
              <div className="flex gap-1 rounded-lg border border-border bg-secondary/50 p-1">
                {RANGES.map((r) => (
                  <button
                    key={r.days}
                    onClick={() => setDays(r.days)}
                    className={cx(
                      'flex-1 rounded-md py-1 text-center text-xs font-medium transition-colors',
                      days === r.days ? 'bg-brand text-white shadow-xs' : 'text-muted-foreground hover:text-foreground'
                    )}
                  >
                    {r.days}d
                  </button>
                ))}
              </div>
            </div>

            {/* Product filter */}
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">Product Filter</Label>
              <Select value={productFilter} onValueChange={setProductFilter}>
                <SelectTrigger className="h-9 text-xs">
                  <SelectValue placeholder="All products" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="All">All products</SelectItem>
                  {allProducts.map((p) => (
                    <SelectItem key={p.sku} value={p.sku}>
                      {p.name} ({p.sku})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Supplier filter */}
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">Supplier Filter</Label>
              <Select value={supplierFilter} onValueChange={setSupplierFilter}>
                <SelectTrigger className="h-9 text-xs">
                  <SelectValue placeholder="All suppliers" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="All">All suppliers</SelectItem>
                  {(supQ.data?.suppliers ?? []).map((s) => (
                    <SelectItem key={s.supplierId} value={s.supplierId}>
                      {s.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Search */}
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">Search Records</Label>
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Filter table rows…"
                  className="h-9 pl-8 text-xs"
                />
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* KPI Cards summary */}
      {reportData.summaryCards && reportData.summaryCards.length > 0 && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {reportData.summaryCards.map((card, i) => (
            <Card key={i} className="card-surface">
              <CardContent className="p-4">
                <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{card.label}</p>
                <p className="tabular mt-1 text-lg font-bold text-foreground sm:text-xl">{card.value}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Interactive Report Preview Table */}
      <Card className="card-surface overflow-hidden">
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <div className="flex items-center gap-2">
            <h4 className="text-sm font-semibold text-foreground">Interactive Preview</h4>
            <span className="text-xs text-muted-foreground">
              Showing {displayedRows.length} of {reportData.rows.length} rows
            </span>
          </div>
          <span className="text-[11px] text-muted-foreground">Source: your stored records</span>
        </div>
        {reportData.note && <p className="border-b border-border px-5 py-2 text-[11px] text-muted-foreground">{reportData.note}</p>}

        <div className="max-h-[460px] overflow-auto">
          <Table>
            <TableHeader className="sticky top-0 z-10 bg-secondary/80 backdrop-blur-xs">
              <TableRow className="border-border hover:bg-transparent">
                {reportData.headers.map((h, i) => (
                  <TableHead
                    key={i}
                    className="whitespace-nowrap text-[11px] font-semibold uppercase tracking-wider text-muted-foreground"
                  >
                    {h}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {displayedRows.slice(0, 50).map((row, rIdx) => (
                <TableRow key={rIdx} className="border-border hover:bg-secondary/40">
                  {row.map((cell, cIdx) => (
                    <TableCell
                      key={cIdx}
                      className={cx(
                        'tabular whitespace-nowrap text-xs',
                        cIdx === 0 && 'font-medium text-foreground',
                        String(cell).startsWith('+') && 'font-semibold text-success',
                        String(cell).startsWith('-') && 'font-semibold text-danger'
                      )}
                    >
                      {cell}
                    </TableCell>
                  ))}
                </TableRow>
              ))}

              {displayedRows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={Math.max(1, reportData.headers.length)} className="py-12 text-center text-xs text-muted-foreground">
                    {loading ? 'Building the report…' : 'No records match the current filters. Try selecting \'All\' or clearing search terms.'}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      </Card>

      {/* Report Generation History Audit Trail */}
      <Card className="card-surface">
        <div className="border-b border-border px-5 py-3.5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 text-brand-soft" />
              <h4 className="text-sm font-semibold text-foreground">Report Generation Audit History</h4>
            </div>
            <span className="text-xs text-muted-foreground">{reportHistory.length} exports logged</span>
          </div>
        </div>

        <div className="divide-y divide-border">
          {reportHistory.slice(0, 5).map((r) => (
            <div key={r.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-xs">
              <div className="flex items-center gap-3">
                <Badge variant="outline" className="uppercase font-mono text-[10px]">
                  {r.format}
                </Badge>
                <div>
                  <p className="font-medium text-foreground">{r.title}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {r.rowCount} records · Filter: {r.filters.product || 'All'} · Generated {formatDateTime(r.generatedAt)}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    if (r.format === 'xlsx') handleExportXLSX()
                    else if (r.format === 'pdf') handleExportPDF()
                    else handleExportCSV()
                  }}
                  className="h-8 gap-1 text-xs text-brand-soft hover:text-brand"
                >
                  <Download className="h-3.5 w-3.5" /> Download Again
                </Button>
              </div>
            </div>
          ))}

          {reportHistory.length === 0 && (
            <div className="p-6 text-center text-xs text-muted-foreground">
              No previous reports generated. Export a report above to start your audit history.
            </div>
          )}
        </div>
      </Card>
    </div>
  )
}
