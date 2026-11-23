import { useCallback, useState } from 'react'
import { toast } from 'sonner'
import { api, ApiError, type ApiAgentRun } from '@/lib/api'
import { useDataStore } from '@/store/DataStore'

/** "Run check now": one agent run (POST /api/agent/runs), then refresh everything it may have touched. */
export function useRunAgentCheck() {
  const store = useDataStore()
  const [running, setRunning] = useState(false)
  const runCheck = useCallback(async () => {
    setRunning(true)
    try {
      const { run } = await api<{ run: ApiAgentRun }>('/api/agent/runs', { method: 'POST' })
      store.invalidate('runs', 'approvals', 'activity', 'negotiations', 'products', 'analytics', 'escrow', 'wallet')
      if (run.status === 'skipped') toast.info('Check skipped', { description: run.summary })
      else toast.success('Check complete', { description: run.summary })
      return run
    } catch (e) {
      toast.error('Couldn’t run the check', { description: e instanceof ApiError ? e.message : undefined })
      return null
    } finally {
      setRunning(false)
    }
  }, [store])
  return { runCheck, running }
}
