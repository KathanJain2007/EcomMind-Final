/**
 * The one list of EcomMind agents, shared with the backend (backend/app/data/agents.json).
 * The server seeds and prices agent calls from the same file, so names and prices
 * shown on the landing page match what the wallet is charged.
 */
import registry from '../../backend/app/data/agents.json'

export interface RegistryAgent {
  id: string; name: string; short: string; type: 'Compute' | 'Data' | 'Service'; operation: string
  /** Paise. */
  pricePerCall: number; unit: string; latency: string; icon: string; capabilities: string[]; description: string; event: string
}

export const CORE_AGENT = registry.core
export const SPECIALIST_AGENTS = registry.specialists as RegistryAgent[]
