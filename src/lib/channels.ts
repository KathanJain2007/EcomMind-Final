/** Live connections to sales channels. Types follow connections.view and items_out in backend/app/services/connections.py. */
import { useEffect, useState } from 'react'
import { api } from '@/lib/api'

export type LiveChannel = 'shopify' | 'amazon' | 'flipkart'

export interface ChannelConnection {
  mode: 'live' | 'file'; label: 'Live sync' | 'File import'; canConnect: boolean; needsShop: boolean
  status: 'none' | 'active' | 'reconnect'
  // Only while a store is connected:
  id?: string; shopName?: string; connectedAt?: string; lastSyncAt?: string | null; firstSyncDone?: boolean; comparedAt?: string | null; busy?: boolean
  error?: string | null; pushStock?: boolean; pushPrice?: boolean; canPushPrice?: boolean; accessEndsAt?: string | null
  linked?: number; unlinked?: number; heldOrders?: number; oversold?: number; waitingUpdates?: number; updateError?: string | null; due?: boolean
}

export interface ChannelItem {
  id: number; title: string; outsideSku: string; sku: string | null; productName: string | null; ignored: boolean; fulfilledBy: 'seller' | 'channel'
  price: number | null; quantity: number | null; ourPrice: number | null; ourQuantity: number | null; heldOrders: number; error: string | null
}

export interface ChannelDetail {
  connection: ChannelConnection
  items: { unlinked: ChannelItem[]; ignored: ChannelItem[]; linked: ChannelItem[]; differences: ChannelItem[]; comparedAt: string | null }
}

type SyncResult = { connection: ChannelConnection; result: 'completed' | 'partial' | 'failed' | 'busy' }

/** One request may run for a minute at most, so a long sync takes several. Stops when it is done, or when something needs a wait or the seller. */
export async function syncChannel(channel: LiveChannel, light: boolean, onProgress: (c: ChannelConnection) => void, post = api): Promise<SyncResult> {
  let r = await post<SyncResult>(`/api/channels/${channel}/sync${light ? '?light=true' : ''}`, { method: 'POST' })
  for (let n = 0; n < 15 && r.result === 'partial' && !r.connection.error; n++) {
    onProgress(r.connection)
    r = await post<SyncResult>(`/api/channels/${channel}/sync?light=true`, { method: 'POST' })
  }
  return r
}

const PROBLEMS: Record<string, string> = {
  signed_out: 'You were signed out on the way back. Sign in, then connect again.',
  refused: 'The connection wasn’t approved, so nothing was connected.',
  connection_expired: 'That attempt took too long, so it was stopped. Connect again.',
  store_in_use: 'This store is already connected to another EcomMind account. Disconnect it there first.',
  rupees_only: 'EcomMind works in rupees, and this store sells in another currency.',
}

/** What to tell a seller who comes back from a channel without a connection. */
export const problemText = (code: string) => PROBLEMS[code] ?? 'The store couldn’t be connected. Try again in a few minutes.'

let live: Promise<LiveChannel[]> | undefined

/** The channels any seller can connect today. Starts empty: a page says "File import" until the server says otherwise. */
export function useLiveChannels(): LiveChannel[] {
  const [ids, setIds] = useState<LiveChannel[]>([])
  useEffect(() => {
    let on = true
    live ??= api<{ live: LiveChannel[] }>('/api/channels').then((r) => r.live)
    live.then((l) => { if (on) setIds(l) }).catch(() => { live = undefined })
    return () => { on = false }
  }, [])
  return ids
}

export const CHANNELS = [
  { id: 'amazon', name: 'Amazon' }, { id: 'flipkart', name: 'Flipkart' }, { id: 'shopify', name: 'Shopify' }, { id: 'meesho', name: 'Meesho' }, { id: 'instagram', name: 'Instagram' },
] as const
export const modeOf = (id: string, liveIds: readonly string[]) => (liveIds.includes(id) ? 'Live sync' as const : 'File import' as const)

/** "Amazon, Flipkart and Shopify" */
export const nameList = (names: string[]) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`)
