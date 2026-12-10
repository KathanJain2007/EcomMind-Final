/**
 * Public details shown on the site's information pages. One place, so a change here updates the
 * footer, Contact, Privacy and Terms together.
 */

/**
 * The address people write to about accounts, data requests and grievances. Empty until the
 * team's inbox is set up: the pages then say so instead of showing an address nobody reads.
 */
export const CONTACT_EMAIL: string = (import.meta.env.VITE_CONTACT_EMAIL as string | undefined) ?? ''

/** Shown as "Last updated" on Privacy, Terms and Data & Security. */
export const POLICIES_UPDATED = '10 December 2026'
