/**
 * Password strength rules for new passwords (sign-up and password reset).
 *
 * Kept rule-for-rule identical to backend/app/validation/password.py, so the
 * form and the API give the same answer. A password is accepted when it:
 *
 * 1. is 10-128 characters long;
 * 2. mixes at least three of: lowercase, UPPERCASE, numbers, symbols;
 * 3. isn't a common password, even with digits/symbols added or letters swapped
 *    for look-alikes (P@ssw0rd123 counts as "password");
 * 4. doesn't contain the person's name, Gmail username or business name;
 * 5. avoids simple patterns: 4+ repeated characters (aaaa), runs (abcd, 1234,
 *    4321) or keyboard rows (qwer, asdf).
 */

export const PASSWORD_MIN = 10
export const PASSWORD_MAX = 128

export type PasswordIssue = 'too_short' | 'too_long' | 'variety' | 'common' | 'personal' | 'pattern'

export const PASSWORD_MESSAGES: Record<PasswordIssue, string> = {
  too_short: `Use at least ${PASSWORD_MIN} characters.`,
  too_long: `Use at most ${PASSWORD_MAX} characters.`,
  variety: 'Mix at least three of: lowercase, UPPERCASE, numbers and symbols.',
  common: 'This is a common password that’s easy to guess.',
  personal: 'Don’t use your name, Gmail username or business name in your password.',
  pattern: 'Avoid simple patterns like aaaa, abcd, 1234 or qwerty.',
}

const COMMON = new Set([
  'password', 'passw', 'passwd', 'qwerty', 'qwertyuiop', 'asdfgh', 'asdfghjkl', 'zxcvbnm', 'letmein', 'welcome', 'admin',
  'administrator', 'iloveyou', 'monkey', 'dragon', 'master', 'sunshine', 'princess', 'football', 'cricket', 'baseball',
  'shadow', 'superman', 'batman', 'trustno', 'whatever', 'freedom', 'starwars', 'hello', 'charlie', 'secret', 'login',
  'abc', 'abcdef', 'india', 'bharat', 'mumbai', 'delhi', 'bangalore', 'bengaluru', 'chennai', 'kolkata', 'hyderabad',
  'krishna', 'ganesh', 'jaishriram', 'omsairam', 'lovely', 'sweety', 'computer', 'internet', 'google', 'gmail',
  'ecommind', 'seller', 'business', 'shop', 'store', 'changeme', 'default', 'test', 'testing', 'guest', 'user',
  'pokemon', 'naruto', 'liverpool', 'chelsea', 'arsenal', 'manchester', 'michael', 'jordan', 'jennifer',
])
const LOOKALIKES: Record<string, string> = { '0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's', '!': 'i', '|': 'l', '8': 'b' }
const KEYBOARD_ROWS = ['qwertyuiop', 'asdfghjkl', 'zxcvbnm', '1234567890']
const SEQUENCES = ['abcdefghijklmnopqrstuvwxyz', '0123456789']

const swap = (s: string) => s.replace(/[0134578@$!|]/g, (c) => LOOKALIKES[c] ?? c)
const reverse = (s: string) => s.split('').reverse().join('')

function classes(pw: string): number {
  return [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter((r) => r.test(pw)).length
}

function personalTokens(name: string, email: string, business: string): string[] {
  const tokens = new Set<string>()
  for (const part of name.toLowerCase().split(/[^a-z0-9]+/)) if (part.length >= 3) tokens.add(part)
  const local = email.toLowerCase().split('@')[0].split('+')[0]
  if (local.replace(/\./g, '').length >= 3) tokens.add(local.replace(/\./g, ''))
  for (const part of local.split(/[^a-z0-9]+/)) if (part.length >= 3) tokens.add(part)
  for (const part of business.toLowerCase().split(/[^a-z0-9]+/)) if (part.length >= 4) tokens.add(part)
  return [...tokens]
}

function hasPattern(pw: string): boolean {
  const low = pw.toLowerCase()
  if (/(.)\1{3,}/.test(low)) return true
  for (let i = 0; i + 4 <= low.length; i++) {
    const chunk = low.slice(i, i + 4)
    for (const seq of [...SEQUENCES, ...KEYBOARD_ROWS]) if (seq.includes(chunk) || reverse(seq).includes(chunk)) return true
  }
  return false
}

function isCommon(pw: string): boolean {
  const low = pw.toLowerCase()
  // Strip padding like "2024!" first, then undo look-alikes inside: "P@ssw0rd2024!" -> "p@ssw0rd" -> "password".
  const core = swap(low.replace(/^[0-9\W_]+|[0-9\W_]+$/g, ''))
  const letters = swap(low).replace(/[^a-z]/g, '')
  return COMMON.has(core) || COMMON.has(letters)
}

export interface PasswordCheck {
  ok: boolean
  issues: PasswordIssue[]
  /** 0 weak .. 4 strong, for the strength meter. */
  score: number
  message?: string
}

export interface PasswordContext { name?: string; email?: string; business?: string }

export function checkPassword(pw: string, ctx: PasswordContext = {}): PasswordCheck {
  const issues: PasswordIssue[] = []
  if (pw.length < PASSWORD_MIN) issues.push('too_short')
  if (pw.length > PASSWORD_MAX) issues.push('too_long')
  if (classes(pw) < 3) issues.push('variety')
  if (isCommon(pw)) issues.push('common')
  const low = pw.toLowerCase()
  const swapped = swap(low)
  if (personalTokens(ctx.name ?? '', ctx.email ?? '', ctx.business ?? '').some((t) => low.includes(t) || swapped.includes(t))) issues.push('personal')
  if (hasPattern(pw)) issues.push('pattern')
  let score = 0
  if (pw) {
    score = Math.min(4, Number(pw.length >= PASSWORD_MIN) + Number(pw.length >= 14) + Number(classes(pw) >= 3) + Number(classes(pw) === 4))
    if (issues.length) score = Math.min(score, 1)
  }
  return { ok: issues.length === 0, issues, score, message: issues.length ? PASSWORD_MESSAGES[issues[0]] : undefined }
}

/** The form's error for a new password: the first problem, phrased as an instruction. */
export function passwordError(pw: string, ctx: PasswordContext = {}): string | undefined {
  if (!pw) return 'Choose a password.'
  const r = checkPassword(pw, ctx)
  return r.ok ? undefined : `Choose a stronger password. ${r.message}`
}
