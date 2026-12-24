/**
 * "Continue with Google" using Google Identity Services.
 *
 * Google draws its own button (required by its branding rules). When the person
 * picks an account, Google gives this page a signed ID token, which the server
 * checks against Google's keys before signing in. An existing EcomMind account
 * with the same email signs straight in; otherwise a new one is created.
 *
 * With no GOOGLE_CLIENT_ID on the server the button is hidden in production and
 * shown disabled, with the reason, in development.
 *
 * GoogleCredentialButton is the button alone: it hands over the proof and leaves
 * what to do with it to the caller (deleting an account also asks for one).
 * Google refuses to run inside the desktop app, so there the button opens the
 * browser and the proof is a one-time code instead of a token.
 */
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'
import { desktopBridge } from '@/lib/desktop'
import { DesktopGoogleButton } from './DesktopGoogleButton'
import { GoogleLogo } from './GoogleLogo'

const GIS_SRC = 'https://accounts.google.com/gsi/client'

interface GoogleIdApi {
  initialize: (config: Record<string, unknown>) => void
  renderButton: (el: HTMLElement, options: Record<string, unknown>) => void
}
declare global {
  interface Window { google?: { accounts?: { id?: GoogleIdApi } } }
}

let gisLoading: Promise<GoogleIdApi> | null = null
function loadGis(): Promise<GoogleIdApi> {
  if (window.google?.accounts?.id) return Promise.resolve(window.google.accounts.id)
  gisLoading ??= new Promise((resolve, reject) => {
    const s = document.createElement('script')
    s.src = GIS_SRC
    s.async = true
    s.onload = () => (window.google?.accounts?.id ? resolve(window.google.accounts.id) : reject(new Error('Google sign-in failed to load')))
    s.onerror = () => { gisLoading = null; reject(new Error('Google sign-in failed to load')) }
    document.head.appendChild(s)
  })
  return gisLoading
}

/** Google's signed token, or in the desktop app a one-time code from the browser. */
export type GoogleProof = { credential: string } | { appCode: string; appVerifier: string }

let configRequest: Promise<{ enabled: boolean; clientId: string | null }> | null = null

export function GoogleButton({ mode, remember = true, onError }: { mode: 'signin' | 'signup'; remember?: boolean; onError?: (msg: string) => void }) {
  const { googleLogin } = useApp()
  const navigate = useNavigate()
  return (
    <GoogleCredentialButton text={mode === 'signup' ? 'signup_with' : 'continue_with'} onProof={async (proof) => {
      try {
        const me = await googleLogin(proof, remember)
        toast.success(me.created ? 'Account created with Google' : 'Signed in with Google', { description: me.user.email })
        navigate(me.business?.onboarded ? '/overview' : '/onboarding')
      } catch (e) {
        onError?.(e instanceof ApiError ? e.message : 'Google sign-in didn’t work. Try again.')
      }
    }} />
  )
}

export function GoogleCredentialButton({ text, confirm = false, onProof }: {
  text: 'signup_with' | 'continue_with'
  /** Proving it's you while signed in, rather than signing in. */
  confirm?: boolean
  onProof: (proof: GoogleProof) => void | Promise<void>
}) {
  const holder = useRef<HTMLDivElement>(null)
  const [config, setConfig] = useState<{ enabled: boolean; clientId: string | null } | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [busy, setBusy] = useState(false)
  // The Google callback is registered once; keep it reading the latest props.
  const latest = useRef(onProof)
  latest.current = onProof

  useEffect(() => {
    configRequest ??= api<{ enabled: boolean; clientId: string | null }>('/api/auth/google/config')
      .catch(() => { configRequest = null; return { enabled: false, clientId: null } })
    configRequest.then(setConfig)
  }, [])

  useEffect(() => {
    if (!config?.enabled || !config.clientId || desktopBridge()) return
    let alive = true
    loadGis().then((gis) => {
      if (!alive || !holder.current) return
      gis.initialize({
        client_id: config.clientId,
        ux_mode: 'popup',
        auto_select: false,
        cancel_on_tap_outside: true,
        callback: async (resp: { credential?: string }) => {
          if (!resp.credential) return
          setBusy(true)
          try { await latest.current({ credential: resp.credential }) } finally { setBusy(false) }
        },
      })
      const width = Math.round(Math.min(400, Math.max(220, holder.current.offsetWidth)))
      gis.renderButton(holder.current, {
        type: 'standard', theme: 'filled_blue', size: 'large', shape: 'pill', logo_alignment: 'left', width,
        text,
      })
    }).catch(() => { if (alive) setLoadError(true) })
    return () => { alive = false }
  }, [config, text])

  if (!config) return <div className="h-10" aria-hidden />
  if (!config.enabled) {
    if (!import.meta.env.DEV) return null
    return (
      <div className="space-y-1">
        <button type="button" disabled className="flex h-10 w-full cursor-not-allowed items-center justify-center gap-2.5 rounded-full border border-border bg-card text-sm font-medium text-muted-foreground opacity-70">
          <GoogleLogo /> Continue with Google
        </button>
        <p className="text-center text-[11px] text-muted-foreground">Google sign-in is off: set GOOGLE_CLIENT_ID on the server to turn it on.</p>
      </div>
    )
  }
  if (desktopBridge()) return <DesktopGoogleButton label={text === 'signup_with' ? 'Sign up with Google' : 'Continue with Google'} confirm={confirm} onProof={onProof} />
  return (
    <div className="relative">
      <div ref={holder} className="flex min-h-10 w-full justify-center [color-scheme:light]" />
      {busy && (
        <div role="status" className="absolute inset-0 flex items-center justify-center gap-2 rounded-full bg-card/90 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> Signing in with Google…
        </div>
      )}
      {loadError && <p className="text-center text-xs text-danger">Couldn’t load Google sign-in. Check your connection, or sign in with email.</p>}
    </div>
  )
}

/** The "or" line between Google and the email form. */
export function OrDivider() {
  return (
    <div className="my-5 flex items-center gap-3 text-xs text-muted-foreground">
      <span className="h-px flex-1 bg-border" /> or <span className="h-px flex-1 bg-border" />
    </div>
  )
}
