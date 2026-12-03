import { afterEach, describe, expect, it, vi } from 'vitest'
import { exportToPDF } from './export'

describe('exportToPDF', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('escapes report data so it cannot become markup or script', () => {
    let written = ''
    const report = { document: { open() {}, write(html: string) { written = html }, close() {} }, focus: vi.fn(), print: vi.fn() }
    vi.stubGlobal('window', { open: () => report, setTimeout: (fn: () => void) => fn() })

    exportToPDF(
      'Sales <b>report</b>',
      'Last 30 days',
      ['Product', 'Revenue'],
      [['<img src=x onerror="alert(1)">', 1200], ['Mugs & "Cups"', '<script>steal()</script>']],
      [{ label: '<svg onload=alert(2)>', value: 5 }],
      { storeName: '</div><script>alert(3)</script>', gstin: '27AAPFU0939F1ZV' },
    )

    expect(written).not.toMatch(/<img|<svg|<script/i)
    expect(written).toContain('&lt;img src=x onerror=&quot;alert(1)&quot;&gt;')
    expect(written).toContain('Mugs &amp; &quot;Cups&quot;')
    expect(written).toContain('&lt;/div&gt;&lt;script&gt;alert(3)&lt;/script&gt;')
    // Printing is started by the app, not by a script inside the report (the CSP would block that).
    expect(report.print).toHaveBeenCalled()
  })
})

describe('downloadXLSX', () => {
  it('writes a real .xlsx with text kept as text', async () => {
    const saved: { name?: string; blob?: Blob } = {}
    vi.doMock('write-excel-file/browser', async () => {
      const real = await vi.importActual<typeof import('write-excel-file/universal')>('write-excel-file/universal')
      return {
        default: (...args: Parameters<typeof real.default>) => {
          const out = real.default(...args)
          return { toFile: async (name: string) => { saved.name = name; saved.blob = await out.toBlob() } }
        },
      }
    })
    vi.resetModules()
    const { downloadXLSX, xlsxColumnWidths } = await import('./export')
    await downloadXLSX('report', 'Sales: 30 days?', ['Product', 'Revenue'], [['=HYPERLINK("http://x")', 1200.5], ['Mugs', -3]])
    expect(saved.name).toBe('report.xlsx')
    const bytes = new Uint8Array(await saved.blob!.arrayBuffer())
    expect([...bytes.slice(0, 2)]).toEqual([0x50, 0x4b]) // a zip, as every .xlsx is
    const { unzipSync, strFromU8 } = await import('fflate')
    const files = unzipSync(bytes)
    const sheet = strFromU8(files['xl/worksheets/sheet1.xml'])
    expect(sheet).not.toContain('<f>') // no formulas
    expect(sheet).toContain('<v>1200.5</v>')
    expect(sheet).toContain('<v>-3</v>')
    expect(strFromU8(files['xl/workbook.xml'])).toContain('name="Sales 30 days"')
    expect(xlsxColumnWidths(['A', 'Long header name'], [['x'.repeat(80), 1]])).toEqual([45, 19])
    vi.doUnmock('write-excel-file/browser')
  })
})
