import { Link } from 'react-router'
import BrandMark from '@/components/BrandMark'
import { useDocumentMeta } from '@/lib/useDocumentMeta'

/** In-app 404. Production serves the static 404.html for unknown paths; this covers links inside the app. */
export default function NotFound() {
  useDocumentMeta({ title: 'Page not found · EcomMind', noindex: true })
  return (
    <main className="flex min-h-dvh items-center justify-center bg-background px-4">
      <div className="max-w-md text-center">
        <BrandMark className="mx-auto h-12 w-12" />
        <h1 className="mt-6 text-2xl font-bold tracking-tight">This page doesn&apos;t exist</h1>
        <p className="mt-2 text-sm text-muted-foreground">The link may be old or mistyped. Everything in EcomMind starts from the home page.</p>
        <Link to="/" className="btn-glow mt-6 inline-flex rounded-full px-5 py-2.5 text-sm font-semibold text-white">Go to EcomMind</Link>
      </div>
    </main>
  )
}
