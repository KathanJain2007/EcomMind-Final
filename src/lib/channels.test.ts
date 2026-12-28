import { describe, expect, it, vi } from 'vitest'
import { modeOf, nameList, problemText, syncChannel, type ChannelConnection } from './channels'

const c = (error: string | null = null) => ({ status: 'active', error }) as ChannelConnection

describe('syncChannel', () => {
  it('keeps going while a sync is only part done', async () => {
    const post = vi.fn().mockResolvedValueOnce({ result: 'partial', connection: c() }).mockResolvedValueOnce({ result: 'partial', connection: c() })
      .mockResolvedValue({ result: 'completed', connection: c() })
    const seen = vi.fn()
    expect((await syncChannel('shopify', false, seen, post)).result).toBe('completed')
    expect(post.mock.calls.map((x) => x[0])).toEqual(['/api/channels/shopify/sync', '/api/channels/shopify/sync?light=true', '/api/channels/shopify/sync?light=true'])
    expect(seen).toHaveBeenCalledTimes(2)
  })
  it('stops when the channel asks for a wait, and never loops for ever', async () => {
    const busy = vi.fn().mockResolvedValue({ result: 'partial', connection: c('Amazon asked EcomMind to slow down.') })
    await syncChannel('amazon', true, () => {}, busy)
    expect(busy).toHaveBeenCalledTimes(1)
    const endless = vi.fn().mockResolvedValue({ result: 'partial', connection: c() })
    await syncChannel('amazon', true, () => {}, endless)
    expect(endless).toHaveBeenCalledTimes(16)
  })
})

it('says File import unless the server says a channel is live', () => {
  expect([modeOf('shopify', []), modeOf('shopify', ['shopify']), modeOf('meesho', ['shopify'])]).toEqual(['File import', 'Live sync', 'File import'])
  expect([nameList(['A']), nameList(['A', 'B', 'C'])]).toEqual(['A', 'A, B and C'])
  expect(problemText('store_in_use')).toContain('another EcomMind account')
  expect(problemText('<b>')).toContain('couldn’t be connected')
})
