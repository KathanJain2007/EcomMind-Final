import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const html = readFileSync('index.html', 'utf8')
const vercel = JSON.parse(readFileSync('vercel.json', 'utf8'))
const csp: string = vercel.headers[0].headers.find((h: { key: string }) => h.key === 'Content-Security-Policy').value

describe('index.html inline script', () => {
  it('is allowed by the CSP hash in vercel.json', () => {
    const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1])
    expect(scripts).toHaveLength(1)
    const hash = createHash('sha256').update(scripts[0]).digest('base64')
    expect(csp).toContain(`'sha256-${hash}'`)
  })

  it('uses the same storage keys as the app', () => {
    expect(readFileSync('src/store/ThemeContext.tsx', 'utf8')).toContain("'ecommind.theme'")
    expect(readFileSync('src/lib/sessionHint.ts', 'utf8')).toContain("'ecommind.session-hint'")
    expect(html).toContain("'ecommind.theme'")
    expect(html).toContain("'ecommind.session-hint'")
  })
})
