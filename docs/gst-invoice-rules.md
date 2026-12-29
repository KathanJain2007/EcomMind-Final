# GST invoices in EcomMind: rules and questions for the accountant

**Status: waiting for an accountant's answers. No invoice has been built yet.**
Rules read on 28 December 2026. This is a plan for software, not tax advice.

EcomMind is software for small online sellers in India. We want it to make GST invoices and credit notes for orders
a seller bills directly, and a file for Tally. It won't file returns, e-invoices or e-way bills.

**For the accountant:** please answer the 16 questions in part 3. Each has a suggested answer, so "yes" is enough where
you agree. Please also correct anything wrong in part 1.

## 1. Rules we will follow

### Who gets an invoice from EcomMind

| Sale | What EcomMind does | Why |
|---|---|---|
| Shopify, Instagram, orders the seller records | Can make the invoice | The seller bills the customer directly |
| Amazon, Flipkart, Meesho | Never makes one | The order's invoice normally comes through the marketplace, so a second one would count the sale twice. Amazon's [Easy Ship help page](https://sellercentral.amazon.in/help/hub/reference/external/G202115210) says a seller's own invoice must use the invoice number shown in Seller Central. Flipkart and Meesho: see question 1 |
| Cancelled before dispatch, demo data, or no GSTIN | Never makes one | There is no sale to bill, or the seller may not collect GST ([CGST Act, section 32](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter7/section32_v1.00.html)) |

The seller's GSTIN must also be found active on GST records, and the seller must confirm that it is theirs.

### What the invoice shows

From [CGST Rule 46](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html):

- Seller's name, address and GSTIN
- Invoice number and date
- Customer's name, address and GSTIN, if the customer is registered
- For an unregistered customer: name, address, delivery address, state and state code when the taxable value is ₹50,000
  or more, or when the customer asks for them
- For each product: HSN code, description, quantity and unit, total value, taxable value after discount, tax rate and
  tax amount
- Place of supply with the state's name, for a sale to another state
- Delivery address, when it differs from the place of supply
- Whether tax is payable on reverse charge
- Signature or digital signature. The rule waives it for an electronic invoice issued under the Information Technology
  Act, 2000 (question 12)

HSN digits, from [Notification 78/2020](https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-78-central-tax-english-2020.pdf):
at least 4 up to ₹5 crore turnover in the previous year, at least 6 above that. Up to ₹5 crore, the code is optional on
invoices to unregistered customers. EcomMind will always ask for it.

Copies, from [Rule 48](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule48_v1.00.html):
original for recipient, duplicate for transporter, triplicate for supplier.

If anything required is missing, EcomMind says what it is and doesn't issue the invoice.

### When it is issued

Before or when the goods leave, from [section 31](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter7/section31_v1.00.html).

### Numbers

- At most 16 characters: letters, digits, `-` and `/`. Consecutive, and unique within a financial year (Rule 46).
- A new series starts on 1 April, India time. Invoices and credit notes have separate series.
- Example: `INV/26-27/000001` and `CRN/26-27/000001`, each exactly 16 characters.
- A number is taken in the same database step that saves the invoice. If saving fails, the number is not used up. Two
  invoices made together wait for each other, so there is no gap and no repeat.

### An issued invoice never changes

The seller's details, customer's details, HSN code, rate and amounts are copied onto the invoice when it is issued.
Editing a product later changes nothing on it. Corrections are credit notes.

### Which tax applies

- **Seller's state and place of supply are the same:** CGST and SGST, half each. (UTGST replaces SGST in some union
  territories: question 6.)
- **They differ:** IGST.
- **Place of supply, unregistered customer:** the state of the customer's address on the invoice. If the delivery
  address differs from the billing address, the delivery state counts
  ([Circular 209/3/2024](https://gstcouncil.gov.in/sites/default/files/2024-09/circular-no-209-03-2024.pdf)).
- **Place of supply, registered customer:** where the goods are delivered. If they go to someone else on the buyer's
  instruction, it is the buyer's principal place of business. We read this in the government's page of the
  [IGST Bill, section 10](https://cbic-gst.gov.in/hindi/IGST-bill-e.html), because the current Act's page wouldn't open.
  Please confirm it still holds.

### Working out the tax

- EcomMind prices include GST. Tax = price × rate ÷ (100 + rate), from
  [Rule 35](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter4/rule35_v1.00.html).
- A discount given at the time of sale lowers the taxable value and is shown on the invoice
  ([section 15](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter4/section15_v1.00.html)).
- Each product line is worked out at its own rate, then the lines are added up.

### Rounding

Amounts are kept in whole paise.
[Section 170](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter21/section170_v1.00.html)
rounds tax payable under the Act to the nearest rupee. It doesn't say whether that means each invoice (question 5).

### Credit notes

- For returned goods, or where the invoice charged too much
  ([section 34](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter7/section34_v1.00.html)).
- Shows: seller's details, the words "Credit note", number, date, customer's details, the original invoice's number and
  date, taxable value, rate and tax ([Rule 53(1A)](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule53_v1.00.html)).
- Uses the rates and state saved on the original invoice, not today's product details.
- All credit notes against one invoice can never add up to more than that invoice.
- Must be declared in a return by 30 November after the financial year of the sale, or by the annual return if that is
  earlier. EcomMind will warn when a note is late.

### E-way bills

A warning appears when a consignment is worth more than ₹50,000 including tax
([Rule 138](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter16/rule138_v1.00.html)),
with a link to [ewaybillgst.gov.in](https://ewaybillgst.gov.in). EcomMind never says it has filed one. Some states set
other limits for movement inside the state (question 14).

### Exports

- **Sales register:** every invoice and credit note.
- **GST summary:** by rate and by HSN code.
- **Tally file:** sales, credit notes, marketplace fees, TCS and TDS.

Each export states how its totals compare with Profit & Loss and Payouts, and lists any difference with the reason.

### Not included

E-invoices, exports and SEZ sales, reverse charge, cess, advance receipts and services.

## 2. What EcomMind doesn't store yet

These have to be added before invoices can work:

- the seller's registered address and state code
- the customer's name, address and GSTIN
- discounts, and delivery charges paid by the customer
- several products on one invoice, for orders that aren't from a connected store

Customer details are private, so they will be protected, shown only to the seller, and covered by export and deletion.

## 3. Questions for the accountant

1. **Marketplaces.** Do Flipkart and Meesho always produce the customer's invoice on the seller's behalf? Is it right that
   EcomMind never makes one for Amazon, Flipkart or Meesho?
   *Suggested: yes.*
2. **Shopify.** Some sellers already use another invoicing app there. Is it enough to ask each seller to confirm that nothing else
   issues their invoices before turning this on?
   *Suggested: yes.*
3. **Small sales.** For unregistered customers who don't ask for an invoice, section 31 and Rule 46 allow one combined invoice a day
   for sales under ₹200. Should EcomMind offer that, or make an invoice for every order?
   *Suggested: every order.*
4. **Customer details below ₹50,000.** Is the state name alone enough for an unregistered customer who hasn't asked for more?
   *Suggested: yes, and add name and address when we have them.*
5. **Rounding.** Should each invoice keep paise, or be rounded to the nearest rupee with a "round off" line? Should CGST and SGST
   always be equal, even if that moves the total by one paisa?
   *Suggested: keep paise on tax lines, no round-off line, and make CGST and SGST equal. The one paisa goes into the
   taxable value, so the customer's total never changes.*
6. **Union territories.** Which ones should show UTGST instead of SGST?
   *Suggested: Andaman and Nicobar Islands, Chandigarh, Dadra and Nagar Haveli and Daman and Diu, Ladakh, and Lakshadweep.*
7. **Delivery and COD charges.** Should a charge paid by the customer be taxed at the product's rate? With products at different rates,
   how should it be split?
   *Suggested: product's rate, split by each product's value.*
8. **Exempt (0%) products.** Should these get a bill of supply (Rule 49), and a mixed order to an unregistered customer one combined
   "invoice-cum-bill of supply" (Rule 46A)?
   *Suggested: yes to both.*
9. **Composition sellers.** They issue a bill of supply without tax. Should EcomMind leave them out for now?
   *Suggested: yes, block them with a clear message.*
10. **Undelivered orders.** When a parcel comes back undelivered after an invoice was issued, is a full credit note right?
    *Suggested: yes.*
11. **Refund without a return.** If the seller refunds part of the price but the customer keeps the product, should this be a GST credit note?
    Section 15(3)(b) and section 34 changed from 1 November 2026. What must EcomMind ask for?
    *Suggested: the seller chooses between a GST credit note and a refund with no tax change, with no default.*
12. **Signature.** Does a PDF sent electronically need a digital signature, or is a line such as "computer-generated invoice" enough?
    *Suggested: leave a signature space, and let the seller add an image of their signature.*
13. **Numbering.** Is one series for the whole business right, or should each sales channel have its own? Can a seller who already issued
    invoices this year start from their next number?
    *Suggested: one series, and the seller sets the starting number once, before the first invoice.*
14. **E-way bills.** Is a general warning above ₹50,000 enough, with a note that some states use other limits?
    *Suggested: yes.*
15. **Keeping records.** Section 36 asks sellers to keep records for 72 months from the due date of the annual return. EcomMind erases everything
    when an account is deleted. Is it enough to make the seller download all invoices first?
    *Suggested: yes, with a clear warning.*
16. **Tally.** Which ledger names should the file use for sales by rate, CGST, SGST, IGST, marketplace fees, input GST on those fees, TCS, TDS and
    the bank? Should marketplace sales go in one entry a day or one per order?
    *Suggested: the seller can rename every ledger, and one entry per order.*

After these answers we build the invoices and send you sample invoices, a credit note and a Tally file. No seller can use
them until you approve the samples.
