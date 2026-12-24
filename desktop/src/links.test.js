import { describe, expect, it } from 'vitest'
import { destination, parseSignInLink, signInUrl } from './links.js'

const SITE = 'https://ecommind.example'
const C = 'c'.repeat(43)

describe('desktop links', () => {
  it('keeps only the site inside the app', () => {
    expect(destination(`${SITE}/overview`, SITE)).toBe('app')
    expect(destination('https://ecommind.example.evil.com/', SITE)).toBe('browser')
    expect(destination('https://accounts.google.com/', SITE)).toBe('browser')
    expect(destination('mailto:a@b.co', SITE)).toBe('browser')
    for (const bad of ['file:///etc/passwd', 'javascript:alert(1)', 'http://ecommind.example/', 'ms-settings:', 'nope']) {
      expect(destination(bad, SITE)).toBe('block')
    }
  })

  it('reads only well-formed sign-in links', () => {
    expect(parseSignInLink(`ecommind://signin?code=${'a'.repeat(43)}&challenge=${C}`)).toEqual({ code: 'a'.repeat(43), challenge: C })
    for (const bad of [`ecommind://other?code=${'a'.repeat(43)}&challenge=${C}`, `ecommind://signin?code=a&challenge=${C}`, `https://signin?code=${'a'.repeat(43)}&challenge=${C}`, '--flag', 'ecommind://signin']) {
      expect(parseSignInLink(bad)).toBeNull()
    }
  })

  it('builds the browser address and refuses anything odd', () => {
    expect(signInUrl(SITE, C, false)).toBe(`${SITE}/desktop-login?challenge=${C}`)
    expect(signInUrl(SITE, C, true)).toBe(`${SITE}/desktop-login?challenge=${C}&confirm=1`)
    for (const bad of ['x', `${C}&next=//evil`, undefined, {}]) expect(() => signInUrl(SITE, bad, false)).toThrow()
  })
})
