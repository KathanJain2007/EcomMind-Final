import { describe, expect, it } from 'vitest'
import { formatOptions, HSN_OK, parseOptions } from './catalogue'

describe('variant options', () => {
  it('reads and writes the same text', () => {
    expect(parseOptions('Size: L, Colour: Black')).toEqual({ Size: 'L', Colour: 'Black' })
    expect(formatOptions(parseOptions('Size:L,Colour:Black'))).toBe('Size: L, Colour: Black')
    expect(parseOptions('')).toEqual({})
  })
  it('refuses text without a name or value', () => {
    expect(parseOptions('Large')).toBeNull()
    expect(parseOptions('Size:')).toBeNull()
  })
})

it('accepts 4, 6 and 8 digit HSN codes or none', () => {
  expect(['', '8518', '851830', '85183000'].every((c) => HSN_OK.test(c))).toBe(true)
  expect(['851', '85A8', '85183'].some((c) => HSN_OK.test(c))).toBe(false)
})
