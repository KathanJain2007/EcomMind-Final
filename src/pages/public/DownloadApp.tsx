import { useEffect, useState, type ReactNode } from 'react'
import { Apple, Download, Loader2, Monitor } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { detectOs, type DesktopOs } from '@/lib/desktop'

type Release = { version: string; url: string } | null
type Releases = { mac: Release; windows: Release }

const PLATFORMS: { id: Exclude<DesktopOs, null>; name: string; needs: string; icon: ReactNode; steps: string[]; warning: string }[] = [
  {
    id: 'mac', name: 'Mac', needs: 'macOS 12 or later. Apple silicon and Intel.', icon: <Apple className="h-6 w-6" aria-hidden />,
    steps: ['Open the downloaded file.', 'Drag EcomMind into Applications.', 'Close that window and eject “Install EcomMind”.', 'Open EcomMind from Applications or Launchpad.'],
    warning: 'If your Mac says it can’t verify the app, open System Settings, then Privacy & Security, and choose Open Anyway. Apple hasn’t checked this app yet.',
  },
  {
    id: 'windows', name: 'Windows', needs: 'Windows 10 or 11, 64-bit.', icon: <Monitor className="h-6 w-6" aria-hidden />,
    steps: ['Open the downloaded file.', 'EcomMind installs and opens by itself.', 'Find it later in the Start menu.'],
    warning: 'If Windows shows “Windows protected your PC”, choose More info, then Run anyway. The app isn’t registered with Microsoft yet.',
  },
]

/** The Download page's cards. Which installers exist comes from the server, so publishing one needs no website change. */
export default function DownloadApp() {
  const [releases, setReleases] = useState<Releases | null>(null)
  const [failed, setFailed] = useState(false)
  const os = detectOs(navigator.userAgent, navigator.maxTouchPoints)
  useEffect(() => { api<Releases>('/api/desktop/release').then(setReleases).catch(() => setFailed(true)) }, [])
  const ordered = [...PLATFORMS].sort((a, b) => Number(b.id === os) - Number(a.id === os))

  return (
    <>
      <p className="mt-4 max-w-2xl text-[15px] leading-relaxed text-muted-foreground">
        The same EcomMind in its own window, with the same account and data. It needs an internet connection, and every improvement to the website appears in the app too.
      </p>
      <div className="mt-10 grid gap-5 md:grid-cols-2">
        {ordered.map((p) => {
          const release = releases?.[p.id]
          return (
            <section key={p.id} aria-labelledby={`dl-${p.id}`} className="card-surface flex flex-col rounded-3xl border border-border p-6">
              <div className="flex items-center gap-3">
                {p.icon}
                <h2 id={`dl-${p.id}`} className="text-xl font-bold tracking-tight">{p.name}</h2>
                {p.id === os && <span className="ml-auto rounded-full bg-brand/10 px-2.5 py-1 text-xs font-medium text-brand-soft">Your computer</span>}
              </div>
              <p className="mt-2 text-sm text-muted-foreground">{p.needs}</p>
              <div className="mt-5" aria-live="polite">
                {release ? (
                  <>
                    <Button asChild className="btn-glow h-11 w-full border-0 text-white"><a href={release.url}><Download aria-hidden /> Download for {p.name}</a></Button>
                    <p className="mt-2 text-center text-xs text-muted-foreground">Version {release.version}</p>
                  </>
                ) : (
                  <p className="flex h-11 items-center justify-center gap-2 rounded-full border border-border bg-secondary/40 text-sm text-muted-foreground">
                    {!releases && !failed ? <><Loader2 className="h-4 w-4 animate-spin" aria-hidden /> Checking…</> : failed ? 'Couldn’t check. Reload the page.' : 'Coming soon'}
                  </p>
                )}
              </div>
              {release && (
                <>
                  <ol className="mt-5 list-decimal space-y-1.5 pl-5 text-sm text-muted-foreground">{p.steps.map((s) => <li key={s}>{s}</li>)}</ol>
                  <p className="mt-4 text-xs leading-relaxed text-muted-foreground">{p.warning}</p>
                </>
              )}
            </section>
          )
        })}
      </div>
    </>
  )
}
