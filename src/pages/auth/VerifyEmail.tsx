import { useEffect, useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { Loader2, MailCheck } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'
import { AuthShell } from './AuthShell'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useDocumentMeta } from '@/lib/useDocumentMeta'

const RESEND_SECONDS = 60

/**
 * Proves the person owns the email address they signed up with: we email a 6-digit code and
 * the workspace stays locked until it's entered. (Google sign-in skips this, since
 * Google has already confirmed the address.)
 */
export default function VerifyEmail() {
  useDocumentMeta({ title: 'Verify your email · EcomMind', noindex: true })
  const { auth, refreshMe, logout } = useApp()
  const navigate = useNavigate()
  const location = useLocation()
  const codeSent = !!(location.state as { codeSent?: boolean } | null)?.codeSent
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [cooldown, setCooldown] = useState(codeSent ? RESEND_SECONDS : 0)

  useEffect(() => {
    if (cooldown <= 0) return
    const t = window.setTimeout(() => setCooldown((c) => c - 1), 1000)
    return () => window.clearTimeout(t)
  }, [cooldown])

  const resend = async () => {
    setSending(true)
    setError(null)
    try {
      await api('/api/auth/verification/send', { method: 'POST' })
      toast.success('Code sent', { description: `Check ${auth.email} (and the spam folder).` })
      setCooldown(RESEND_SECONDS)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Couldn’t send a code. Try again.')
    } finally {
      setSending(false)
    }
  }

  const confirm = async (e: FormEvent) => {
    e.preventDefault()
    if (!/^\d{6}$/.test(code)) { setError('Enter the 6-digit code from the email.'); return }
    setBusy(true)
    setError(null)
    try {
      await api('/api/auth/verification/confirm', { body: { code } })
      const me = await refreshMe()
      toast.success('Email verified', { description: auth.email })
      navigate(me?.business?.onboarded ? '/overview' : '/onboarding', { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Couldn’t check the code. Try again.')
      setCode('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthShell>
      <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-xl bg-brand/15 text-brand-soft">
        <MailCheck className="h-5 w-5" aria-hidden />
      </div>
      <h2 className="text-2xl font-bold tracking-tight">Verify your email</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {codeSent ? 'We sent a 6-digit code to ' : 'Send a 6-digit code to '}
        <span className="font-medium text-foreground">{auth.email}</span>. Enter it below to open your workspace.
      </p>

      <form onSubmit={confirm} className="mt-6 space-y-4" noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="verify-code">6-digit code</Label>
          <Input
            id="verify-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="123456" autoFocus
            value={code} onChange={(e) => { setCode(e.target.value.replace(/\D/g, '')); setError(null) }}
            aria-invalid={!!error} aria-describedby={error ? 'verify-error' : undefined}
            className="h-12 text-center font-mono text-lg tracking-[0.5em]"
          />
        </div>
        {error && <p id="verify-error" role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>}
        <Button type="submit" className="btn-glow h-10 w-full border-0 text-white" disabled={busy || code.length !== 6}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Verify and continue'}
        </Button>
      </form>

      <div className="mt-5 flex items-center justify-between text-xs">
        <button type="button" onClick={resend} disabled={sending || cooldown > 0} className="font-medium text-brand-soft hover:underline disabled:cursor-not-allowed disabled:text-muted-foreground disabled:no-underline">
          {sending ? 'Sending…' : cooldown > 0 ? `Resend code in ${cooldown}s` : codeSent ? 'Resend code' : 'Send code'}
        </button>
        <button type="button" onClick={async () => { await logout(); navigate('/login', { replace: true }) }} className="text-muted-foreground hover:text-foreground">
          Use a different account
        </button>
      </div>
      <p className="mt-6 text-[11px] leading-relaxed text-muted-foreground">
        Codes expire after 10 minutes and allow 5 tries. Didn’t get one? Check spam, or sign in with Google instead.
      </p>
    </AuthShell>
  )
}
