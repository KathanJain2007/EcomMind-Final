import { describe, expect, it } from 'vitest'
import { appLink, challengeFor, detectOs, newVerifier } from './desktop'

describe('desktop app helpers', () => {
  it('makes the same challenge as the server (RFC 7636 example)', async () => {
    expect(await challengeFor('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM')
    const a = await newVerifier()
    expect(a.verifier).toMatch(/^[\w-]{43}$/)
    expect(a.challenge).toMatch(/^[\w-]{43}$/)
    expect((await newVerifier()).verifier).not.toBe(a.verifier)
  })

  it('builds the link that reopens the app', () => {
    expect(appLink('a_b-c', 'x_y')).toBe('ecommind://signin?code=a_b-c&challenge=x_y')
  })

  it('offers the right installer, and none on phones', () => {
    expect(detectOs('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605')).toBe('mac')
    expect(detectOs('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605', 5)).toBeNull()
    expect(detectOs('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe('windows')
    expect(detectOs('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)')).toBeNull()
    expect(detectOs('Mozilla/5.0 (Linux; Android 15)')).toBeNull()
  })
})
