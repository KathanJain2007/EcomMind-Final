import { upload } from '@/lib/api'

export type DatasetKey = 'products' | 'sales' | 'orders' | 'order_returns' | 'returns' | 'supplier_quotes' | 'logistics' | 'mandate' | 'settlements'

/** One imported dataset (a CSV file or one sheet of a workbook), as stored on the server. */
export interface ImportBatch {
  id: string
  dataset: DatasetKey
  datasetLabel: string
  fileName: string
  sheet: string | null
  source: 'import_page' | 'onboarding'
  status: 'completed' | 'failed'
  rowsTotal: number
  created: number
  updated: number
  unchanged: number
  failed: number
  imported: number
  errors: { row: number | null; message: string }[]
  createdAt: string
  duplicate: boolean
  /** The marketplace export it was recognised as, and how its columns were matched. */
  format: string | null
  matchedBy: string | null
}

/** What the server would read from one table of a file, before anything is saved. */
export interface PreviewTable {
  sheet: string | null; headers: string[]; rows: number; samples: Record<string, string>[]
  dataset: DatasetKey | null; detected: boolean; format: string | null; matchedBy: string | null
  mapping: Record<string, string>; channel: string | null; missing: string[]; needsChannel: boolean; ready: boolean
}
export interface ImportPreview {
  tables: PreviewTable[]
  datasets: { key: DatasetKey; label: string; required: string[]; optional: string[]; hasChannel: boolean }[]
}

export const previewImport = (file: File, dataset?: string) => upload<ImportPreview>('/api/imports/preview', file, { fields: { dataset } })

/**
 * Upload a CSV or XLSX file to the import service. The Import Data page and
 * onboarding both use this, so there is one import pipeline: the server parses,
 * validates and stores the rows and returns a summary per dataset.
 */
export async function uploadImport(file: File, opts: { dataset?: string; source?: 'import_page' | 'onboarding'; mapping?: Record<string, string>; channel?: string; sheet?: string } = {}): Promise<ImportBatch[]> {
  const res = await upload<{ batches?: ImportBatch[] }>('/api/imports', file, { fields: {
    dataset: opts.dataset, source: opts.source ?? 'import_page', mapping: opts.mapping && JSON.stringify(opts.mapping), channel: opts.channel, sheet: opts.sheet,
  } })
  return res.batches ?? []
}

export function summarize(b: ImportBatch): string {
  if (b.duplicate) return `${b.fileName} was already imported on ${new Date(b.createdAt).toLocaleString('en-IN')}; nothing changed.`
  const parts = [`${b.created} new`, `${b.updated} updated`]
  if (b.unchanged) parts.push(`${b.unchanged} unchanged`)
  if (b.failed) parts.push(`${b.failed} skipped`)
  return `${b.datasetLabel}: ${parts.join(', ')} of ${b.rowsTotal} rows.`
}
