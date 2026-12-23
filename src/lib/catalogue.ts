/** Rates a product can carry. 12% and 28% are kept for stock and sales from before the September 2025 change. */
export const GST_RATES = [0, 0.25, 1.5, 3, 5, 12, 18, 28, 40]

export const HSN_OK = /^(\d{4}|\d{6}|\d{8})?$/

/** "Size: L, Colour: Black" ↔ { Size: 'L', Colour: 'Black' } */
export function parseOptions(text: string): Record<string, string> | null {
  const out: Record<string, string> = {}
  for (const part of text.split(',')) {
    if (!part.trim()) continue
    const i = part.indexOf(':')
    const k = part.slice(0, i).trim(), v = part.slice(i + 1).trim()
    if (i < 1 || !k || !v) return null
    out[k] = v
  }
  return out
}

export const formatOptions = (o: Record<string, string> | null | undefined) => Object.entries(o ?? {}).map(([k, v]) => `${k}: ${v}`).join(', ')

/** Fit a photo into 1000×1000 and save it as JPEG, so it stays well under the upload limit. */
export async function shrinkImage(file: File, max = 1000): Promise<Blob> {
  const img = await createImageBitmap(file)
  const scale = Math.min(1, max / Math.max(img.width, img.height))
  if (scale === 1 && file.size < 300_000) { img.close(); return file }
  const c = document.createElement('canvas')
  c.width = Math.round(img.width * scale)
  c.height = Math.round(img.height * scale)
  const ctx = c.getContext('2d')
  if (!ctx) { img.close(); return file }
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, c.width, c.height)
  ctx.drawImage(img, 0, 0, c.width, c.height)
  img.close()
  return await new Promise((ok) => c.toBlob((b) => ok(b ?? file), 'image/jpeg', 0.85))
}
