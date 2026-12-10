import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { ArrowLeft, Loader2, Play } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'
import { emailError } from '@/lib/validation/email'
import { passwordError } from '@/lib/validation/password'
import { AuthModeSwitch } from './AuthShell'
import type { DemoRouteState } from '@/pages/landing/authCta'
import { GoogleButton, OrDivider } from '@/components/auth/GoogleButton'
import { PasswordInput, PasswordStrength } from '@/components/auth/PasswordFields'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/ui/checkbox'

const DEMO_OPEN_DELAY_MS = 600

export default function Login() {
  const { login, demoLogin } = useApp()
  const navigate = useNavigate()
  const location = useLocation()
  const wantsDemo = !!(location.state as DemoRouteState | null)?.startDemo
  const [autoDemoRunning, setAutoDemoRunning] = useState(false)
  const [demoRunning, setDemoRunning] = useState(false)
  const [view, setView] = useState<'signin' | 'forgot'>('signin')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [remember, setRemember] = useState(true)
  const [loading, setLoading] = useState(false)
  const [errors, setErrors] = useState<{ email?: string; password?: string; form?: string }>({})
  const [emailTouched, setEmailTouched] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const errs: typeof errors = {}
    const em = emailError(email)
    if (em) errs.email = em
    if (!password) errs.password = 'Enter your password.'
    setErrors(errs)
    setEmailTouched(true)
    if (Object.keys(errs).length) return
    setLoading(true)
    try {
      const me = await login(email.trim(), password, remember)
      toast.success('Welcome back', { description: 'Signed in to EcomMind.' })
      navigate(me.user.needsVerification ? '/verify-email' : me.business?.onboarded ? '/overview' : '/onboarding')
    } catch (err) {
      if (err instanceof ApiError && err.field === 'email') setErrors({ email: err.message })
      else setErrors({ form: err instanceof ApiError ? err.message : 'Sign-in failed. Try again.' })
      setPassword('')
    } finally {
      setLoading(false)
    }
  }

  const demo = async () => {
    setLoading(true)
    setDemoRunning(true)
    try {
      await demoLogin()
      navigate('/overview')
    } catch (err) {
      setErrors({ form: err instanceof ApiError ? err.message : 'Demo login failed.' })
    } finally {
      setLoading(false)
      setDemoRunning(false)
    }
  }

  // "Try the Live Demo" on the landing page arrives here and runs the same handler as the button.
  // It waits for the dialog to finish opening; closing the dialog before then cancels it.
  useEffect(() => {
    if (!wantsDemo) return
    const timer = window.setTimeout(() => {
      setAutoDemoRunning(true)
      navigate('/login', { replace: true, state: null })
      demo().finally(() => setAutoDemoRunning(false))
    }, DEMO_OPEN_DELAY_MS)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantsDemo])

  if (wantsDemo || autoDemoRunning) {
    return (
      <div role="status" className="flex flex-col items-center py-14 text-center">
        <Loader2 className="h-8 w-8 animate-spin text-brand-soft" aria-hidden />
        <h2 className="mt-5 text-xl font-bold tracking-tight">Opening the live demo</h2>
        <p className="mt-1.5 text-sm text-muted-foreground">Loading UrbanNest Living, a sample business.</p>
      </div>
    )
  }

  if (view === 'forgot') return <ForgotPassword initialEmail={email} remember={remember} onBack={() => setView('signin')} />

  return (
    <>
      <AuthModeSwitch />
      <h2 className="text-2xl font-bold tracking-tight">Welcome back</h2>
      <p className="mt-1 text-sm text-muted-foreground">Sign in to your autonomous commerce workspace.</p>

      <div className="mt-6">
        <GoogleButton mode="signin" remember={remember} onError={(msg) => setErrors({ form: msg })} />
      </div>
      <OrDivider />

      <form onSubmit={submit} className="space-y-4" noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="email">Email</Label>
          <Input
            id="email" type="email" autoComplete="username" placeholder="you@yourbusiness.in" value={email}
            onChange={(e) => { setEmail(e.target.value); if (emailTouched) setErrors((x) => ({ ...x, email: emailError(e.target.value), form: undefined })) }}
            onBlur={() => { setEmailTouched(true); if (email) setErrors((x) => ({ ...x, email: emailError(email) })) }}
            aria-invalid={!!errors.email} aria-describedby={errors.email ? 'email-error' : 'email-hint'}
          />
          {errors.email
            ? <p id="email-error" className="text-xs text-danger">{errors.email}</p>
            : <p id="email-hint" className="text-xs text-muted-foreground">The email address you signed up with.</p>}
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <Label htmlFor="password">Password</Label>
            <button type="button" onClick={() => { setErrors({}); setView('forgot') }} className="text-xs font-medium text-brand-soft hover:underline">
              Forgot password?
            </button>
          </div>
          <PasswordInput id="password" autoComplete="current-password" placeholder="••••••••" value={password}
            onChange={(e) => { setPassword(e.target.value); setErrors((x) => ({ ...x, password: undefined, form: undefined })) }}
            aria-invalid={!!errors.password} aria-describedby={errors.password ? 'password-error' : undefined} />
          {errors.password && <p id="password-error" className="text-xs text-danger">{errors.password}</p>}
        </div>
        {errors.form && <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{errors.form}</p>}
        <div className="flex items-center gap-2">
          <Checkbox id="remember" checked={remember} onCheckedChange={(c) => setRemember(c === true)} />
          <Label htmlFor="remember" className="text-sm font-normal text-muted-foreground">Keep me signed in on this device</Label>
        </div>
        <Button type="submit" className="btn-glow h-10 w-full border-0 text-white" disabled={loading}>
          {loading && !demoRunning ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Sign in'}
        </Button>
      </form>

      <OrDivider />

      <Button variant="outline" className="h-10 w-full border-brand/40 bg-brand/10 text-brand-soft hover:bg-brand/20 hover:text-brand-soft" onClick={demo} disabled={loading}>
        {demoRunning ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <Play className="h-4 w-4" aria-hidden />} Demo Login — explore with sample data
      </Button>

      <p className="mt-6 text-center text-sm text-muted-foreground">
        New to EcomMind?{' '}
        <Link to="/register" className="font-medium text-brand-soft hover:underline">Create an account</Link>
      </p>
    </>
  )
}

/** Forgot password: email a 6-digit code to the address, then set a new strong password with it. */
function ForgotPassword({ initialEmail, remember, onBack }: { initialEmail: string; remember: boolean; onBack: () => void }) {
  const { resetPassword } = useApp()
  const navigate = useNavigate()
  const [step, setStep] = useState<'email' | 'reset'>('email')
  const [email, setEmail] = useState(initialEmail)
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [errors, setErrors] = useState<{ email?: string; code?: string; password?: string; confirm?: string; form?: string }>({})

  const sendCode = async (e?: FormEvent) => {
    e?.preventDefault()
    const em = emailError(email)
    setErrors({ email: em })
    if (em) return
    setBusy(true)
    try {
      const r = await api<{ message: string }>('/api/auth/password/forgot', { body: { email: email.trim() } })
      setNotice(r.message)
      setStep('reset')
    } catch (err) {
      setErrors({ form: err instanceof ApiError ? err.message : 'Couldn’t send the code. Try again.' })
    } finally {
      setBusy(false)
    }
  }

  const reset = async (e: FormEvent) => {
    e.preventDefault()
    const errs: typeof errors = {}
    if (!/^\d{6}$/.test(code)) errs.code = 'Enter the 6-digit code from the email.'
    const pe = passwordError(password, { email })
    if (pe) errs.password = pe
    if (confirm !== password) errs.confirm = 'The two passwords don’t match.'
    setErrors(errs)
    if (Object.keys(errs).length) return
    setBusy(true)
    try {
      const me = await resetPassword({ email: email.trim(), code, password, confirmPassword: confirm, remember })
      toast.success('Password changed', { description: 'You’re signed in, and signed out everywhere else.' })
      navigate(me.business?.onboarded ? '/overview' : '/onboarding')
    } catch (err) {
      if (err instanceof ApiError && err.field === 'code') setErrors({ code: err.message })
      else if (err instanceof ApiError && err.field === 'password') setErrors({ password: err.message })
      else setErrors({ form: err instanceof ApiError ? err.message : 'Couldn’t reset the password. Try again.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button type="button" onClick={onBack} className="mb-5 inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground hover:text-foreground">
        <ArrowLeft className="h-4 w-4" aria-hidden /> Back to sign in
      </button>
      <h2 className="text-2xl font-bold tracking-tight">Reset your password</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {step === 'email' ? 'We’ll email a 6-digit code to your address to prove it’s you.' : notice}
      </p>

      {step === 'email' ? (
        <form onSubmit={sendCode} className="mt-6 space-y-4" noValidate>
          <div className="space-y-1.5">
            <Label htmlFor="reset-email">Email address</Label>
            <Input id="reset-email" type="email" autoComplete="username" placeholder="you@yourbusiness.in" value={email}
              onChange={(e) => setEmail(e.target.value)} aria-invalid={!!errors.email} />
            {errors.email && <p className="text-xs text-danger">{errors.email}</p>}
          </div>
          {errors.form && <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{errors.form}</p>}
          <Button type="submit" className="btn-glow h-10 w-full border-0 text-white" disabled={busy}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Email me a code'}
          </Button>
        </form>
      ) : (
        <form onSubmit={reset} className="mt-6 space-y-4" noValidate>
          <div className="space-y-1.5">
            <Label htmlFor="reset-code">6-digit code</Label>
            <Input id="reset-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="123456" value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} aria-invalid={!!errors.code} className="font-mono tracking-[0.3em]" />
            {errors.code && <p className="text-xs text-danger">{errors.code}</p>}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="reset-password">New password</Label>
            <PasswordInput id="reset-password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)}
              aria-invalid={!!errors.password} aria-describedby="reset-strength" />
            {errors.password && <p className="text-xs text-danger">{errors.password}</p>}
            <PasswordStrength id="reset-strength" password={password} context={{ email }} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="reset-confirm">Re-enter new password</Label>
            <PasswordInput id="reset-confirm" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-invalid={!!errors.confirm} />
            {errors.confirm
              ? <p className="text-xs text-danger">{errors.confirm}</p>
              : confirm && confirm === password ? <p className="text-xs text-success">Passwords match.</p> : null}
          </div>
          {errors.form && <p role="alert" className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{errors.form}</p>}
          <Button type="submit" className="btn-glow h-10 w-full border-0 text-white" disabled={busy}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : 'Set new password and sign in'}
          </Button>
          <button type="button" onClick={() => sendCode()} disabled={busy} className="w-full text-center text-xs font-medium text-brand-soft hover:underline disabled:opacity-50">
            Send a new code
          </button>
        </form>
      )}
    </>
  )
}
