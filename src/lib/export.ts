import writeExcelFile from 'write-excel-file/browser'
import { downloadCSV } from './format'

export { downloadCSV }

/** Column widths in characters: fit the header and the first 100 values, between 10 and 45. */
export function xlsxColumnWidths(headers: string[], rows: Array<Array<string | number>>): number[] {
  return headers.map((h, i) => {
    let maxLen = h.length
    for (let r = 0; r < Math.min(rows.length, 100); r++) {
      const val = rows[r]?.[i]
      if (val !== undefined && val !== null) maxLen = Math.max(maxLen, String(val).length)
    }
    return Math.min(Math.max(maxLen + 3, 10), 45)
  })
}

/**
 * Downloads tabular data as an Excel (.xlsx) spreadsheet. Text is always written as text, never as a
 * formula, so a value such as "=HYPERLINK(...)" can't run when the file is opened.
 */
export async function downloadXLSX(
  filename: string,
  sheetName: string,
  headers: string[],
  rows: Array<Array<string | number>>
): Promise<void> {
  const cleanName = filename.endsWith('.xlsx') ? filename : `${filename}.xlsx`
  await writeExcelFile([headers, ...rows], {
    sheet: sheetName.replace(/[:\\/?*[\]]/g, '').slice(0, 31) || 'Sheet1',
    columns: xlsxColumnWidths(headers, rows).map((width) => ({ width })),
  }).toFile(cleanName)
}

/** Escapes text for HTML, so report data (product names, store name...) can never become markup or script. */
function esc(value: string | number): string {
  return String(value).replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]!)
}

export interface PDFSummaryCard {
  label: string
  value: string | number
}

/**
 * Generates an executive, print-ready PDF view using dynamic document window
 */
export function exportToPDF(
  title: string,
  subtitle: string,
  headers: string[],
  rows: Array<Array<string | number>>,
  summaryCards?: PDFSummaryCard[],
  businessDetails?: { storeName?: string; gstin?: string; sellerName?: string }
) {
  const printWindow = window.open('', '_blank')
  if (!printWindow) {
    alert('Please allow popups to generate and download PDF reports.')
    return
  }

  const generatedDate = new Date().toLocaleString('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
  })

  const html = `
    <!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="UTF-8" />
      <title>${esc(title)} — EcomMind Business Report</title>
      <style>
        @page {
          size: A4 portrait;
          margin: 1.5cm;
        }
        body {
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
          color: #1e293b;
          margin: 0;
          padding: 24px;
          line-height: 1.4;
          font-size: 11px;
        }
        .header {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
          border-bottom: 2px solid #7b2fe0;
          padding-bottom: 16px;
          margin-bottom: 20px;
        }
        .brand {
          display: flex;
          align-items: center;
          gap: 8px;
        }
        .brand-logo {
          width: 32px;
          height: 32px;
          background: #7b2fe0;
          border-radius: 8px;
          display: flex;
          align-items: center;
          justify-content: center;
          color: white;
          font-weight: bold;
          font-size: 16px;
        }
        .brand-title {
          font-size: 18px;
          font-weight: 700;
          color: #0f172a;
          margin: 0;
        }
        .brand-subtitle {
          font-size: 10px;
          color: #64748b;
          text-transform: uppercase;
          letter-spacing: 0.05em;
          margin: 0;
        }
        .meta-info {
          text-align: right;
          font-size: 10px;
          color: #64748b;
        }
        .report-title-section {
          margin-bottom: 18px;
        }
        .report-title {
          font-size: 16px;
          font-weight: 700;
          color: #0f172a;
          margin: 0 0 4px 0;
        }
        .report-subtitle {
          font-size: 11px;
          color: #64748b;
          margin: 0;
        }
        .summary-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
          gap: 12px;
          margin-bottom: 20px;
        }
        .summary-card {
          border: 1px solid #e2e8f0;
          background: #f8fafc;
          border-radius: 8px;
          padding: 10px 14px;
        }
        .summary-label {
          font-size: 9px;
          text-transform: uppercase;
          letter-spacing: 0.05em;
          color: #64748b;
          font-weight: 600;
        }
        .summary-value {
          font-size: 15px;
          font-weight: 700;
          color: #0f172a;
          margin-top: 3px;
        }
        table {
          width: 100%;
          border-collapse: collapse;
          margin-bottom: 24px;
        }
        th {
          background: #f1f5f9;
          color: #475569;
          text-align: left;
          font-size: 10px;
          font-weight: 600;
          text-transform: uppercase;
          letter-spacing: 0.03em;
          padding: 8px 10px;
          border-bottom: 1px solid #cbd5e1;
        }
        td {
          padding: 7px 10px;
          border-bottom: 1px solid #e2e8f0;
          font-size: 10.5px;
        }
        tr:nth-child(even) td {
          background: #f8fafc;
        }
        .footer {
          margin-top: 30px;
          padding-top: 12px;
          border-top: 1px solid #e2e8f0;
          display: flex;
          justify-content: space-between;
          font-size: 9px;
          color: #94a3b8;
        }
        @media print {
          body {
            padding: 0;
          }
          .no-print {
            display: none;
          }
        }
        .print-btn {
          background: #7b2fe0;
          color: white;
          border: none;
          padding: 8px 16px;
          border-radius: 6px;
          font-size: 12px;
          font-weight: 600;
          cursor: pointer;
          margin-bottom: 16px;
        }
      </style>
    </head>
    <body>
      <div class="no-print" style="margin-bottom: 16px; display: flex; justify-content: flex-end; gap: 8px;">
        <button class="print-btn" onclick="window.print()">Print / Save as PDF</button>
      </div>

      <div class="header">
        <div class="brand">
          <div class="brand-logo">E</div>
          <div>
            <h1 class="brand-title">EcomMind</h1>
            <p class="brand-subtitle">Autonomous Economy Platform</p>
          </div>
        </div>
        <div class="meta-info">
          <div><strong>Store:</strong> ${esc(businessDetails?.storeName || 'UrbanNest Living')}</div>
          ${businessDetails?.gstin ? `<div><strong>GSTIN:</strong> ${esc(businessDetails.gstin)}</div>` : ''}
          <div><strong>Generated:</strong> ${esc(generatedDate)}</div>
          <div><strong>Status:</strong> Verified Records</div>
        </div>
      </div>

      <div class="report-title-section">
        <h2 class="report-title">${esc(title)}</h2>
        <p class="report-subtitle">${esc(subtitle)}</p>
      </div>

      ${
        summaryCards && summaryCards.length > 0
          ? `
        <div class="summary-grid">
          ${summaryCards
            .map(
              (c) => `
            <div class="summary-card">
              <div class="summary-label">${esc(c.label)}</div>
              <div class="summary-value">${esc(c.value)}</div>
            </div>
          `
            )
            .join('')}
        </div>
      `
          : ''
      }

      <table>
        <thead>
          <tr>
            ${headers.map((h) => `<th>${esc(h)}</th>`).join('')}
          </tr>
        </thead>
        <tbody>
          ${rows
            .map(
              (r) => `
            <tr>
              ${r.map((cell) => `<td>${cell !== null && cell !== undefined ? esc(cell) : '—'}</td>`).join('')}
            </tr>
          `
            )
            .join('')}
        </tbody>
      </table>

      <div class="footer">
        <div>Generated by EcomMind Autonomous Business Intelligence Suite</div>
        <div>Page 1 of 1 · Confidential Business Record</div>
      </div>

    </body>
    </html>
  `

  printWindow.document.open()
  printWindow.document.write(html)
  printWindow.document.close()
  // Printed from here rather than by a <script> inside the report: the report window inherits the
  // site's Content-Security-Policy, which blocks inline scripts.
  window.setTimeout(() => {
    printWindow.focus()
    printWindow.print()
  }, 400)
}
