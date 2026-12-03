/**
 * "Continue with Google" using Google Identity Services.
 *
 * Google draws its own button (required by its branding rules). When the person
 * picks an account, Google gives this page a signed ID token, which the server
 * checks against Google's keys before signing in. An existing EcomMind account
 * with the same Gmail signs straight in; otherwise a new one is created.
 *
 * With no GOOGLE_CLIENT_ID on the server the button is hidden in production and
 * shown disabled, with the reason, in development.
 */
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { useApp } from '@/store/AppContext'
import { api, ApiError } from '@/lib/api'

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

type GoogleConfig = { enabled: boolean; clientId: string | null }
let configRequest: Promise<GoogleConfig> | null = null

/** The server's Google sign-in settings, fetched once per page load; null while loading. */
function useGoogleConfig() {
  const [config, setConfig] = useState<GoogleConfig | null>(null)
  useEffect(() => {
    let alive = true
    configRequest ??= api<GoogleConfig>('/api/auth/google/config')
      .catch(() => { configRequest = null; return { enabled: false, clientId: null } })
    configRequest.then((c) => { if (alive) setConfig(c) })
    return () => { alive = false }
  }, [])
  return config
}

type GoogleButtonProps = { mode: 'signin' | 'signup'; remember?: boolean; onError?: (msg: string) => void }

/** The Google button followed by the "or" line, or nothing at all when Google sign-in is off. */
export function GoogleSignIn(props: GoogleButtonProps & { className?: string }) {
  const config = useGoogleConfig()
  const { className, ...button } = props
  // Keep the spacing above the email form, without a lone "or" line.
  if (config && !config.enabled && !import.meta.env.DEV) return <div className={className} aria-hidden />
  return (
    <>
      <div className={className}>
        <GoogleButton {...button} />
      </div>
      <OrDivider />
    </>
  )
}

function GoogleButton({ mode, remember = true, onError }: GoogleButtonProps) {
  const { googleLogin } = useApp()
  const navigate = useNavigate()
  const holder = useRef<HTMLDivElement>(null)
  const config = useGoogleConfig()
  const [loadError, setLoadError] = useState(false)
  const [busy, setBusy] = useState(false)
  // The Google callback is registered once; keep it reading the latest props.
  const latest = useRef({ remember, onError })
  latest.current = { remember, onError }

  useEffect(() => {
    if (!config?.enabled || !config.clientId) return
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
          try {
            const me = await googleLogin(resp.credential, latest.current.remember)
            toast.success(me.created ? 'Account created with Google' : 'Signed in with Google', { description: me.user.email })
            navigate(me.business?.onboarded ? '/' : '/onboarding')
          } catch (e) {
            latest.current.onError?.(e instanceof ApiError ? e.message : 'Google sign-in didn’t work. Try again.')
          } finally {
            setBusy(false)
          }
        },
      })
      const width = Math.round(Math.min(400, Math.max(220, holder.current.offsetWidth)))
      gis.renderButton(holder.current, {
        type: 'standard', theme: 'filled_blue', size: 'large', shape: 'pill', logo_alignment: 'left', width,
        text: mode === 'signup' ? 'signup_with' : 'continue_with',
      })
    }).catch(() => { if (alive) setLoadError(true) })
    return () => { alive = false }
  }, [config, googleLogin, navigate, mode])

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

function GoogleLogo() {
  return (
    <svg viewBox="0 0 48 48" className="h-4 w-4" aria-hidden>
      <path fill="#FFC107" d="M43.6 20.1H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.6-.4-3.9z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.1H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.6-.4-3.9z" />
    </svg>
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
