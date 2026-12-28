/**
 * Public details shown on the site's information pages. One place, so a change here updates the
 * footer, Contact, Privacy and Terms together.
 */

/**
 * The address people write to about accounts, data requests and grievances. VITE_CONTACT_EMAIL
 * overrides it at build time (e.g. once a team inbox exists). If both are empty, the pages say
 * the inbox is being set up instead of showing an address nobody reads.
 */
export const CONTACT_EMAIL: string = (import.meta.env.VITE_CONTACT_EMAIL as string | undefined) || 'kathan2007jain@gmail.com'

/** Shown as "Last updated" on Privacy and Terms. */
export const POLICIES_UPDATED = '25 December 2026'
/** Shown as "Last updated" on Data & Security. */
export const SECURITY_UPDATED = '28 December 2026'
