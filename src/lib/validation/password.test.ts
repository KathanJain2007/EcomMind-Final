import { describe, expect, it } from 'vitest'
import { checkPassword, passwordError } from './password'

// The same cases are in backend/tests/test_auth_security.py, so the form and the API agree.
const ctx = { name: 'Asha Rao', email: 'seller.one@gmail.com', business: 'Asha Store' }

describe('password strength', () => {
  it.each([
    ['Short1!', 'too_short'],
    ['alllowercaseletters', 'variety'],
    ['P@ssw0rd2024!', 'common'],
    ['Welcome@2026', 'common'],
    ['Asharao#2026', 'personal'],
    ['Sellerone#2026', 'personal'],
    ['Ashastore#2026', 'personal'],
    ['Xk9#abcdQ2', 'pattern'],
    ['Zz!11119wmQ', 'pattern'],
  ])('refuses %s (%s)', (pw, issue) => {
    const r = checkPassword(pw, ctx)
    expect(r.ok).toBe(false)
    expect(r.issues).toContain(issue)
  })

  it('accepts strong passwords and scores them', () => {
    expect(checkPassword('Tr4de-Desk-Mumbai').ok).toBe(true)
    expect(checkPassword('monsoon-Ledger-42').ok).toBe(true)
    expect(checkPassword('monsoon-Ledger-42', { name: 'Monsoon Traders' }).issues).toEqual(['personal'])
    expect(checkPassword('Password12345!').issues).toEqual(['common', 'pattern'])
    expect(checkPassword('').score).toBe(0)
    expect(checkPassword('Tr4de-Desk-Mumbai-Q9').score).toBe(4)
  })

  it('phrases the first problem as an instruction', () => {
    expect(passwordError('')).toBe('Choose a password.')
    expect(passwordError('password123')).toMatch(/^Choose a stronger password\. /)
    expect(passwordError('Tr4de-Desk-Mumbai')).toBeUndefined()
  })
})
