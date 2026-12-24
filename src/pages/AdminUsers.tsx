import { useEffect, useState } from 'react'
import { BadgeCheck, CalendarPlus, ChevronLeft, ChevronRight, KeyRound, Search, Users } from 'lucide-react'
import type { ApiAdminUsers } from '@/lib/api'
import { formatDateTime, formatNum } from '@/lib/format'
import { useApiQuery } from '@/store/DataStore'
import { EmptyState, MetricCard, PageHeader, PanelError, StatusBadge } from '@/components/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

/** Everyone with an account. The server answers only the site owner; for anyone else this route doesn't exist. */
export default function AdminUsers() {
  const [text, setText] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  useEffect(() => {
    const t = setTimeout(() => { setQuery(text.trim()); setPage(1) }, 300)
    return () => clearTimeout(t)
  }, [text])

  const { data, loading, error, reload } = useApiQuery<ApiAdminUsers>(`/api/admin/users?page=${page}&q=${encodeURIComponent(query)}`, [])
  const s = data?.summary
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / (data?.pageSize ?? 25)))

  return (
    <div>
      <PageHeader title="Users" subtitle="Everyone who has an EcomMind account. Only you can open this page. Demo visitors aren’t listed." />
      {error && <div className="mb-4"><PanelError message={error.message} onRetry={reload} /></div>}

      <div className="mb-5 grid grid-cols-2 gap-3 xl:grid-cols-4">
        <MetricCard loading={!s && loading} label="Total users" value={s ? formatNum(s.total) : '—'} icon={<Users className="h-4 w-4" aria-hidden />} hint="with their own account" />
        <MetricCard loading={!s && loading} label="New this week" value={s ? formatNum(s.last7Days) : '—'} icon={<CalendarPlus className="h-4 w-4" aria-hidden />} hint="joined in the last 7 days" />
        <MetricCard loading={!s && loading} label="Use Google" value={s ? formatNum(s.google) : '—'} icon={<KeyRound className="h-4 w-4" aria-hidden />} hint="signed in with Google at least once" />
        <MetricCard loading={!s && loading} label="Verified email" value={s ? formatNum(s.verified) : '—'} icon={<BadgeCheck className="h-4 w-4" aria-hidden />} hint="proved the inbox is theirs" />
      </div>

      <Card>
        <CardContent className="p-0">
          <div className="relative p-4">
            <Search className="pointer-events-none absolute top-1/2 left-7 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input value={text} onChange={(e) => setText(e.target.value)} maxLength={200} placeholder="Search name, email or business…" aria-label="Search users" className="max-w-sm pl-9" />
          </div>
          {!data && loading ? (
            <div className="space-y-2 p-4 pt-0">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-11" />)}</div>
          ) : data && !data.users.length ? (
            <div className="p-4 pt-0"><EmptyState title={query ? 'No users match' : 'No users yet'} body={query ? 'Try part of a name, email or business.' : 'People appear here once they create an account.'} /></div>
          ) : data && (
            <Table>
              <TableHeader>
                <TableRow><TableHead className="pl-4">Person</TableHead><TableHead>Business</TableHead><TableHead>Signs in with</TableHead><TableHead>Email</TableHead><TableHead className="pr-4">Joined</TableHead></TableRow>
              </TableHeader>
              <TableBody>
                {data.users.map((u) => (
                  <TableRow key={u.id}>
                    <TableCell className="pl-4"><p className="font-medium">{u.name}</p><p className="text-xs text-muted-foreground">{u.email}</p></TableCell>
                    <TableCell><p>{u.business ?? '—'}</p>{!u.onboarded && <p className="text-xs text-muted-foreground">Setup not finished</p>}</TableCell>
                    <TableCell>{u.googleLinked ? 'Google' : 'Password'}</TableCell>
                    <TableCell><StatusBadge label={u.emailVerified ? 'Verified' : 'Not verified'} tone={u.emailVerified ? 'success' : 'warning'} /></TableCell>
                    <TableCell className="tabular pr-4 whitespace-nowrap">{formatDateTime(u.createdAt)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {data && data.total > 0 && (
            <div className="flex items-center justify-between gap-2 border-t border-border px-4 py-3 text-xs text-muted-foreground">
              <span className="tabular">{formatNum(data.total)} {data.total === 1 ? 'person' : 'people'}</span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="icon" className="h-8 w-8" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"><ChevronLeft className="h-4 w-4" /></Button>
                <span className="tabular">Page {page} of {pages}</span>
                <Button variant="outline" size="icon" className="h-8 w-8" disabled={page >= pages} onClick={() => setPage(page + 1)} aria-label="Next page"><ChevronRight className="h-4 w-4" /></Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
