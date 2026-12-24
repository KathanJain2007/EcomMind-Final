import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { CheckCircle2 } from 'lucide-react'
import BrandMark from '@/components/BrandMark'
import { GoogleCredentialButton } from '@/components/auth/GoogleButton'
import { Button } from '@/components/ui/button'
import { api, ApiError } from '@/lib/api'
import { appLink } from '@/lib/desktop'
import { metaFor } from '@/lib/routeMeta'
import { useDocumentMeta } from '@/lib/useDocumentMeta'

/** Opened in the browser by the desktop app: Google confirms who it is, then a one-time code goes back to the app. */
export default function DesktopLogin() {
  const meta = metaFor('/desktop-login')!
  useDocumentMeta({ title: meta.title, description: meta.description, path: meta.path })
  const [params] = useSearchParams()
  const challenge = params.get('challenge') ?? ''
  const confirm = params.get('confirm') === '1'
  const [link, setLink] = useState('')
  const [error, setError] = useState('')

  const finish = async (credential: string) => {
    setError('')
    try {
      const { code } = await api<{ code: string }>('/api/auth/desktop/code', { body: { credential, challenge, confirm } })
      const url = appLink(code, challenge)
      setLink(url)
      window.location.assign(url) // the browser asks before it opens the app
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'That didn’t work. Try again.')
    }
  }

  return (
    <main className="flex min-h-dvh items-center justify-center p-4">
      <div className="card-surface w-full max-w-md rounded-3xl border border-border p-8 text-center">
        <BrandMark className="mx-auto h-12 w-12" />
        {!/^[\w-]{43}$/.test(challenge) ? (
          <>
            <h1 className="mt-5 text-2xl font-bold tracking-tight">Start from the EcomMind app</h1>
            <p className="mt-2 text-sm text-muted-foreground">Open the app and choose Continue with Google. It brings you back here.</p>
          </>
        ) : link ? (
          <div role="status">
            <h1 className="mt-5 flex items-center justify-center gap-2 text-2xl font-bold tracking-tight"><CheckCircle2 className="h-6 w-6 text-success" aria-hidden /> Back to the app</h1>
            <p className="mt-2 text-sm text-muted-foreground">If your browser asks, choose to open EcomMind. You can close this tab afterwards.</p>
            <Button asChild className="btn-glow mt-6 h-10 w-full border-0 text-white"><a href={link}>Open EcomMind</a></Button>
          </div>
        ) : (
          <>
            <h1 className="mt-5 text-2xl font-bold tracking-tight">{confirm ? 'Confirm it’s you' : 'Sign in to the EcomMind app'}</h1>
            <p className="mt-2 mb-6 text-sm text-muted-foreground">
              Choose your Google account to {confirm ? 'confirm in' : 'continue to'} the EcomMind app on this computer. If you didn’t just click Continue with Google in the app, close this tab.
            </p>
            <GoogleCredentialButton text="continue_with" onProof={async (p) => { if ('credential' in p) await finish(p.credential) }} />
            {error && <p role="alert" className="mt-4 text-sm text-danger">{error}</p>}
          </>
        )}
      </div>
    </main>
  )
}
