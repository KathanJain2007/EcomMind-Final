import { useState, type ComponentProps } from 'react'
import { Check, Eye, EyeOff, X } from 'lucide-react'
import { cx } from '@/lib/format'
import { checkPassword, PASSWORD_MIN, type PasswordContext, type PasswordIssue } from '@/lib/validation/password'
import { Input } from '@/components/ui/input'

/** A password input with a Show/Hide button. */
export function PasswordInput({ className, ...props }: Omit<ComponentProps<typeof Input>, 'type'>) {
  const [visible, setVisible] = useState(false)
  return (
    <div className="relative">
      <Input {...props} type={visible ? 'text' : 'password'} className={cx('pr-11', className)} />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? 'Hide password' : 'Show password'}
        aria-pressed={visible}
        className="absolute right-1 top-1/2 flex h-8 w-9 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {visible ? <EyeOff className="h-4 w-4" aria-hidden /> : <Eye className="h-4 w-4" aria-hidden />}
      </button>
    </div>
  )
}

const LEVELS = [
  { label: 'Too weak', bar: 'bg-danger', text: 'text-danger' },
  { label: 'Weak', bar: 'bg-danger', text: 'text-danger' },
  { label: 'Fair', bar: 'bg-warning', text: 'text-warning' },
  { label: 'Good', bar: 'bg-success', text: 'text-success' },
  { label: 'Strong', bar: 'bg-success', text: 'text-success' },
]

const RULES: { issue: PasswordIssue; label: string }[] = [
  { issue: 'too_short', label: `At least ${PASSWORD_MIN} characters` },
  { issue: 'variety', label: 'Three of: lowercase, UPPERCASE, numbers, symbols' },
  { issue: 'common', label: 'Not a common password' },
  { issue: 'personal', label: 'Doesn’t include your name, Gmail or business name' },
  { issue: 'pattern', label: 'No simple patterns (aaaa, 1234, qwerty)' },
]

/** Live strength meter and the rules, ticked off as the password meets them. */
export function PasswordStrength({ password, context, id }: { password: string; context: PasswordContext; id?: string }) {
  if (!password) return null
  const r = checkPassword(password, context)
  const level = r.ok ? Math.max(r.score, 3) : r.score
  const { label, bar, text } = LEVELS[level]
  return (
    <div id={id} className="space-y-2 pt-1" aria-live="polite">
      <div className="flex items-center gap-2">
        <div className="grid flex-1 grid-cols-4 gap-1" aria-hidden>
          {[1, 2, 3, 4].map((i) => <span key={i} className={cx('h-1.5 rounded-full transition-colors', i <= Math.max(level, 1) ? bar : 'bg-border')} />)}
        </div>
        <span className={cx('text-xs font-semibold', text)}>{r.ok ? label : `${label} password`}</span>
      </div>
      <ul className="grid gap-0.5 text-[11px]">
        {RULES.map((rule) => {
          const met = !r.issues.includes(rule.issue)
          return (
            <li key={rule.issue} className={cx('flex items-center gap-1.5', met ? 'text-success' : 'text-muted-foreground')}>
              {met ? <Check className="h-3 w-3 shrink-0" aria-hidden /> : <X className="h-3 w-3 shrink-0" aria-hidden />}
              <span>{rule.label}<span className="sr-only">{met ? ' (met)' : ' (not met)'}</span></span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
