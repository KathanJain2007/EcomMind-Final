/**
 * Email validation: any domain, with Gmail's own rules for Gmail. Rule-for-rule the
 * same as backend/app/validation/email.py. The server repeats every check, so this is
 * for instant feedback only. Ownership is proven by the emailed code or Google sign-in.
 */

export type EmailErrorCode = 'invalid_email' | 'unsupported_email_domain'

export const EMAIL_MESSAGES: Record<EmailErrorCode, string> = {
  invalid_email: 'Please enter a valid email address.',
  unsupported_email_domain: 'That domain can’t receive email. Use an address you can open.',
}

export type EmailCheck =
  | { ok: true; email: string; canonical: string }
  | { ok: false; code: EmailErrorCode; message: string }

const GMAIL_DOMAIN = 'gmail.com'
const GMAIL_DOMAINS = new Set(['gmail.com', 'googlemail.com'])
const RESERVED_DOMAINS = new Set(['example.com', 'example.net', 'example.org'])
const RESERVED_TLDS = new Set(['test', 'invalid', 'localhost', 'example'])
const LOCAL_ATOM = "[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
const GENERAL_RE = new RegExp(
  `^${LOCAL_ATOM}(?:\\.${LOCAL_ATOM})*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.)+[A-Za-z]{2,63}$`,
)
const GMAIL_USER_RE = /^(?=.{1,30}$)[a-z0-9]+(?:\.[a-z0-9]+)*$/
const GMAIL_TAG_RE = /^[a-z0-9._-]{1,40}$/

const fail = (code: EmailErrorCode): EmailCheck => ({ ok: false, code, message: EMAIL_MESSAGES[code] })

export function validateEmail(raw: unknown): EmailCheck {
  if (typeof raw !== 'string') return fail('invalid_email')
  const value = raw.trim()
  if (!value || value.length > 254 || /\s/.test(value)) return fail('invalid_email')
  if (value.split('@').length !== 2 || !GENERAL_RE.test(value)) return fail('invalid_email')

  const at = value.lastIndexOf('@')
  const local = value.slice(0, at).toLowerCase()
  const domain = value.slice(at + 1).toLowerCase()
  if (local.length > 64) return fail('invalid_email')
  if (RESERVED_DOMAINS.has(domain) || RESERVED_TLDS.has(domain.slice(domain.lastIndexOf('.') + 1))) {
    return fail('unsupported_email_domain')
  }

  if (!GMAIL_DOMAINS.has(domain)) {
    const email = `${local}@${domain}`
    return { ok: true, email, canonical: email }
  }
  const plus = local.indexOf('+')
  const user = plus === -1 ? local : local.slice(0, plus)
  const tag = plus === -1 ? '' : local.slice(plus + 1)
  if (!GMAIL_USER_RE.test(user)) return fail('invalid_email')
  if (plus !== -1 && !GMAIL_TAG_RE.test(tag)) return fail('invalid_email')
  return { ok: true, email: `${local}@${domain}`, canonical: `${user.replaceAll('.', '')}@${GMAIL_DOMAIN}` }
}

/** Message to show under the field, or undefined when the value is fine. */
export function emailError(raw: string): string | undefined {
  const r = validateEmail(raw)
  return r.ok ? undefined : r.message
}
