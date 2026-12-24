import { useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, Loader2, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { ApiError, downloadFile } from '@/lib/api'
import { useApp } from '@/store/AppContext'
import { GoogleCredentialButton, type GoogleProof } from '@/components/auth/GoogleButton'
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const ERASED = [
  'Your name, email address and sign-in details',
  'Your business profile, including GSTIN and address',
  'Products, photos, stock, sales and orders',
  'Suppliers, negotiations, escrow, wallet and payout records',
  'Agent settings, approvals and activity history',
]

/** Two steps before anything happens: what will be erased, then "are you sure?" with proof that it's the owner asking. */
export function DeleteAccountCard() {
  const { auth, me, deleteAccount } = useApp()
  const [step, setStep] = useState<null | 'warning' | 'confirm'>(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [google, setGoogle] = useState<GoogleProof | null>(null)
  const [usePassword, setUsePassword] = useState(false)
  const [error, setError] = useState<{ field?: string; message: string }>()
  const [busy, setBusy] = useState<null | 'download' | 'delete'>(null)
  const withGoogle = !!me?.user.googleLinked && !usePassword
  const emailMatches = email.trim().toLowerCase() === auth.email.toLowerCase()
  const ready = emailMatches && (withGoogle ? !!google : !!password)

  const open = (next: 'warning' | null) => {
    if (busy === 'delete') return
    setStep(next); setEmail(''); setPassword(''); setGoogle(null); setUsePassword(false); setError(undefined)
  }

  const download = async () => {
    setBusy('download')
    try {
      await downloadFile('/api/auth/account/export', undefined, 'ecommind-my-data.zip')
      toast.success('Your data was downloaded')
    } catch (e) {
      toast.error('Couldn’t download your data', { description: e instanceof ApiError ? e.message : 'Try again.' })
    } finally {
      setBusy(null)
    }
  }

  const erase = async () => {
    setBusy('delete')
    setError(undefined)
    try {
      await deleteAccount(!withGoogle || !google ? { email, password } : 'credential' in google ? { email, googleCredential: google.credential } : { email, ...google })
      // Signing out swaps the dashboard for the landing page; wait until that page can show messages.
      setTimeout(() => toast.success('Your account was deleted', { description: 'All your data has been erased from EcomMind.' }), 400)
    } catch (e) {
      setGoogle(null)
      setError({ field: e instanceof ApiError ? e.field : undefined, message: e instanceof ApiError ? e.message : 'Your account wasn’t deleted. Try again.' })
      setBusy(null)
    }
  }

  return (
    <Card className="card-surface border-danger/30">
      <CardContent className="space-y-3 p-5">
        <div className="flex items-center gap-2 text-sm font-semibold"><Trash2 className="h-4 w-4 text-danger" aria-hidden /> Delete account</div>
        <p className="text-sm text-muted-foreground">Permanently erase your account and everything in it. This can’t be undone.</p>
        <Button variant="outline" size="sm" className="border-danger/40 text-danger hover:border-danger hover:bg-danger/10 hover:text-danger" onClick={() => open('warning')}>Delete my account</Button>
      </CardContent>

      <AlertDialog open={step !== null} onOpenChange={(o) => { if (!o) open(null) }}>
        <AlertDialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
          {step === 'confirm' ? (
            <form className="grid gap-4" onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void erase() }}>
              <AlertDialogHeader>
                <AlertDialogTitle>Are you sure you want to delete your account?</AlertDialogTitle>
                <AlertDialogDescription>All your data will be erased straight away. This can’t be undone.</AlertDialogDescription>
              </AlertDialogHeader>
              <div className="space-y-1.5">
                <Label htmlFor="delete-email" className="block leading-snug">Type <span className="font-semibold break-all">{auth.email}</span> to confirm</Label>
                <Input id="delete-email" type="email" autoComplete="off" autoFocus value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={error?.field === 'email'} />
              </div>
              {withGoogle ? (
                <div className="space-y-2">
                  <p className="text-sm font-medium">Confirm it’s you</p>
                  {google
                    ? <p role="status" className="flex items-center gap-2 text-sm text-success"><CheckCircle2 className="h-4 w-4" aria-hidden /> Google account chosen</p>
                    : <GoogleCredentialButton text="continue_with" confirm onProof={(p) => { setGoogle(p); setError(undefined) }} />}
                  <button type="button" className="text-xs text-muted-foreground underline underline-offset-4 hover:text-foreground" onClick={() => { setUsePassword(true); setError(undefined) }}>Use my EcomMind password instead</button>
                </div>
              ) : (
                <div className="space-y-1.5">
                  <Label htmlFor="delete-password">Your password</Label>
                  <Input id="delete-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={error?.field === 'password'} />
                </div>
              )}
              {error && <p role="alert" className="text-sm text-danger">{error.message}</p>}
              <AlertDialogFooter>
                <AlertDialogCancel type="button" disabled={busy === 'delete'}>No, keep my account</AlertDialogCancel>
                <Button type="submit" variant="destructive" disabled={!ready || !!busy}>
                  {busy === 'delete' ? <><Loader2 className="animate-spin" aria-hidden /> Deleting…</> : 'Yes, delete my account'}
                </Button>
              </AlertDialogFooter>
            </form>
          ) : (
            <>
              <AlertDialogHeader>
                <AlertDialogTitle className="flex items-center gap-2"><AlertTriangle className="h-5 w-5 shrink-0 text-danger" aria-hidden /> All your data will be erased</AlertDialogTitle>
                <AlertDialogDescription>Deleting your account permanently removes everything below. This can’t be undone.</AlertDialogDescription>
              </AlertDialogHeader>
              <ul className="list-disc space-y-1 pl-5 text-sm">{ERASED.map((t) => <li key={t}>{t}</li>)}</ul>
              <div className="rounded-xl border border-border bg-secondary/30 p-3.5">
                <p className="text-sm font-medium">Want a copy first?</p>
                <p className="mt-0.5 text-xs text-muted-foreground">Your records as files that open in Excel. Photos and dispute files aren’t included.</p>
                <Button type="button" variant="outline" size="sm" className="mt-2.5" disabled={!!busy} onClick={() => void download()}>
                  {busy === 'download' ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />} Download my data
                </Button>
              </div>
              <AlertDialogFooter>
                <AlertDialogCancel>Keep my account</AlertDialogCancel>
                <Button variant="destructive" onClick={() => setStep('confirm')}>Continue</Button>
              </AlertDialogFooter>
            </>
          )}
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  )
}
