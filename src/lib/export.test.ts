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
