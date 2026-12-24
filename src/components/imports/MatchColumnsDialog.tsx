import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { ApiError } from '@/lib/api'
import { formatNum } from '@/lib/format'
import { uploadImport, type DatasetKey, type ImportBatch, type ImportPreview, type PreviewTable } from '@/lib/imports'
import { StatusBadge } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

const NONE = '-none-'
const CHANNELS = { amazon: 'Amazon', flipkart: 'Flipkart', meesho: 'Meesho', shopify: 'Shopify', instagram: 'Instagram' }
const label = (c: string) => { const t = c.replace(/_/g, ' '); return (t[0].toUpperCase() + t.slice(1)).replace(/\b(sku|gst|hsn|tcs|tds|id|cod|moq|eta)\b/gi, (x) => x.toUpperCase()) }

/** Pick which column of a file holds each value. Mount with a key per file. */
export function MatchColumnsDialog({ file, preview, onClose, onImported }: { file: File; preview: ImportPreview; onClose: () => void; onImported: (b: ImportBatch[]) => void }) {
  const first = Math.max(0, preview.tables.findIndex((t) => !t.ready && t.rows > 0))
  const [index, setIndex] = useState(first)
  const table: PreviewTable | undefined = preview.tables[index]
  const [dataset, setDataset] = useState<DatasetKey | ''>(table?.dataset ?? '')
  const [mapping, setMapping] = useState<Record<string, string>>(table?.mapping ?? {})
  const [channel, setChannel] = useState(table?.channel ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const ds = preview.datasets.find((d) => d.key === dataset)

  const show = (i: number) => {
    const t = preview.tables[i]
    setIndex(i); setDataset(t.dataset ?? ''); setMapping(t.mapping); setChannel(t.channel ?? ''); setError(null)
  }
  if (!table) return null
  const missing = ds ? ds.required.filter((c) => !mapping[c]) : []
  const needsChannel = !!ds?.hasChannel && dataset === 'orders' && !mapping.channel && !channel

  const save = async () => {
    if (!ds) return
    setBusy(true)
    setError(null)
    try {
      const chosen = Object.fromEntries([...ds.required, ...ds.optional].filter((c) => mapping[c]).map((c) => [c, mapping[c]]))
      onImported(await uploadImport(file, { dataset: ds.key, mapping: chosen, channel: mapping.channel ? undefined : channel || undefined, sheet: table.sheet ?? undefined }))
      onClose()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'The file wasn’t imported. Try again.')
    } finally {
      setBusy(false)
    }
  }

  const row = (c: string, required: boolean) => (
    <div key={c} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] items-center gap-3 px-3 py-2">
      <div className="min-w-0">
        <Label htmlFor={`mc-${c}`} className="text-sm">{label(c)}{required && <span className="text-xs font-normal text-muted-foreground"> · required</span>}</Label>
        <p className="truncate text-[11px] text-muted-foreground">{mapping[c] ? `e.g. ${table.samples.map((s) => s[mapping[c]]).find(Boolean) ?? 'empty'}` : required ? 'Choose a column' : 'Not used'}</p>
      </div>
      <Select value={mapping[c] ?? NONE} onValueChange={(v) => setMapping((m) => { const n = { ...m }; if (v === NONE) delete n[c]; else n[c] = v; return n })}>
        <SelectTrigger id={`mc-${c}`} className="w-full min-w-0"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={NONE}>Not in this file</SelectItem>
          {table.headers.map((h) => <SelectItem key={h} value={h}>{h}</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  )

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose() }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Match the columns</DialogTitle>
          <DialogDescription className="break-words">{file.name} · {formatNum(table.rows)} rows. EcomMind remembers your choices for files with the same columns.</DialogDescription>
        </DialogHeader>
        <div className="min-w-0 space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {preview.tables.length > 1 && (
              <div className="space-y-1.5"><Label htmlFor="mc-sheet">Sheet</Label>
                <Select value={String(index)} onValueChange={(v) => show(Number(v))}>
                  <SelectTrigger id="mc-sheet" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>{preview.tables.map((t, i) => <SelectItem key={i} value={String(i)}>{t.sheet ?? file.name}</SelectItem>)}</SelectContent>
                </Select>
              </div>
            )}
            <div className="space-y-1.5"><Label htmlFor="mc-ds">What’s in it</Label>
              <Select value={dataset} onValueChange={(v) => { setDataset(v as DatasetKey); setMapping(v === table.dataset ? table.mapping : {}) }}>
                <SelectTrigger id="mc-ds" className="w-full"><SelectValue placeholder="Choose the kind of data" /></SelectTrigger>
                <SelectContent>{preview.datasets.map((d) => <SelectItem key={d.key} value={d.key}>{d.label}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            {ds?.hasChannel && !mapping.channel && (
              <div className="space-y-1.5"><Label htmlFor="mc-ch">Sales channel of every row</Label>
                <Select value={channel || NONE} onValueChange={(v) => setChannel(v === NONE ? '' : v)}>
                  <SelectTrigger id="mc-ch" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value={NONE}>Not stated</SelectItem>{Object.entries(CHANNELS).map(([id, name]) => <SelectItem key={id} value={id}>{name}</SelectItem>)}</SelectContent>
                </Select>
              </div>
            )}
          </div>
          {table.format && <StatusBadge label={`Recognised: ${table.format}`} tone="info" />}
          {ds && <div className="divide-y divide-border rounded-lg border border-border">{ds.required.map((c) => row(c, true))}{ds.optional.map((c) => row(c, false))}</div>}
          <div>
            <p className="mb-1.5 text-xs font-medium text-muted-foreground">First rows of the file</p>
            <div className="overflow-x-auto rounded-lg border border-border">
              <Table>
                <TableHeader><TableRow className="border-border hover:bg-transparent">{table.headers.map((h) => <TableHead key={h} className="whitespace-nowrap text-[11px]">{h}</TableHead>)}</TableRow></TableHeader>
                <TableBody>{table.samples.map((s, i) => <TableRow key={i} className="border-border">{table.headers.map((h) => <TableCell key={h} className="max-w-48 truncate text-xs">{s[h]}</TableCell>)}</TableRow>)}</TableBody>
              </Table>
            </div>
          </div>
          {error && <p role="alert" className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>}
        </div>
        <DialogFooter className="items-center">
          {ds && (missing.length > 0 || needsChannel) && <p className="mr-auto text-xs text-muted-foreground">Still needed: {[...missing.map(label), ...(needsChannel ? ['Sales channel'] : [])].join(', ')}</p>}
          <Button variant="ghost" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button className="btn-glow border-0 text-white" onClick={save} disabled={busy || !ds || missing.length > 0 || needsChannel}>{busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : `Import ${formatNum(table.rows)} rows`}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
