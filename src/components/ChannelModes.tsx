import { CHANNELS, modeOf, useLiveChannels } from '@/lib/channels'

/** Every sales channel with how it works today: "Live sync" or "File import". The server decides which. */
export function ChannelModes({ className = '' }: { className?: string }) {
  const live = useLiveChannels()
  return (
    <div role="list" className={`flex flex-wrap gap-2 text-sm ${className}`} aria-label="How each channel works today">
      {CHANNELS.map((c) => (
        <div role="listitem" key={c.id} className="rounded-full border border-border px-3 py-1">
          <span className="font-medium text-foreground">{c.name}</span> <span className="text-muted-foreground">{modeOf(c.id, live)}</span>
        </div>
      ))}
    </div>
  )
}
