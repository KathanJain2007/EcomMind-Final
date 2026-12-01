/** Shared bits of the command palette, kept out of the component file for fast refresh. */
export const OPEN_COMMAND_PALETTE = 'ecommind:open-command-palette'

/** Open the palette from anywhere (e.g. the header search button). */
export function openCommandPalette() {
  window.dispatchEvent(new Event(OPEN_COMMAND_PALETTE))
}

export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent)
export const MOD_KEY = isMac ? '⌘' : 'Ctrl'
