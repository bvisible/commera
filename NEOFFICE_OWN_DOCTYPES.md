<!-- //// Neoffice — added file (no upstream equivalent): why each doctype of ours exists -->
# The doctypes of ours in Commera

A shop's data lives in the object the ERP already has: `Website Item`, `Website Profile`, `Quotation`, `Pricing Rule`,
`Coupon Code`, `Loyalty Program`, `Customer Return`. A new doctype comes last, and says here what no doctype of the ERP,
of the theme or of upstream holds. `python3 scripts/neoffice_guards.py check` refuses one without its line, and a line
without its doctype.

`**To settle.**` opens a line whose doctype looks like a twin of another one: it says which.

| Doctype | Why the ERP has none |
| --- | --- |
| `B2B Customer Group` | From `webshop`, with its rows. Child table: the customer groups the shop treats as resellers, in its settings. ERPNext's `Customer Group` has no mark that says so. |
| `Commera Cart Record` | A `Commera Cart` is used again after an order and a visitor's is deleted after 30 days: carts cannot be counted afterwards. One row a cart keeps the day it began, its amount and the quotation it became. The ERP only knows a cart once it is a `Quotation`. |
| `Commera Catalogue Access` | The exception of one customer: catalogues given to them alone, or cut, with who decided and when. The rule itself is on the `Customer Group`; the ERP holds nothing per customer. |
| `Commera Catalogue Choice` | Child table of a reseller's catalogue or feed: a product, a category or a brand, taken in or left out. No table of the ERP mixes the three with an exclusion. |
| `Commera Condition Point` | Child table: a defect of a used unit with its picture, or a check that was done. ERPNext's `Item Website Specification` is a label and a text, with no picture and no kind. |
| `Commera Content Translation` | Upstream's own Content Translation, under a name that does not collide with the theme's doctype of the same name. Not a doctype of ours by design: only its name is. |
| `Commera Country Link` | **To settle.** Child table of one field, the countries an invoice payment is open to. ERPNext's `Price List Country` holds the same single field. |
| `Commera Customer Group Link` | **To settle.** Child table of one field, the customer groups a payment or delivery method is offered to. ERPNext's `POS Customer Group` and `Customer Group Item` hold the same single field. |
| `Commera Gift Card Settings` | What the shop sells as a gift card: the item, the amounts, the validity, the drawing, the e-mail. The cards themselves are the ERP's `Coupon Code`; ERPNext has no settings for selling them. |
| `Commera Installment Plan` | Child table: a way to pay an invoice in several parts, with its range of amounts and its surcharge. The schedule is the ERP's `Payment Terms Template`, which holds neither. |
| `Commera Loyalty Settings` | Whether the shop shows the points, to visitors too, and with which gauge. The points and their value are the ERP's `Loyalty Program`, which knows nothing of a shop's display. |
| `Commera Old Address` | An address the former shop served and where it leads, answered 301. Frappe's `Website Route Redirect` is read as a regular expression at each request and drops the query string, so the token of a product feed. |
| `Commera Partner Access` | A customer's key to the partner API: its shop, its scopes, its quotas, the hash of its secret, who gave it. Frappe's own API key opens the whole session of a user, without scope or quota, and a merchant cannot make one. |
| `Commera Partner Call` | The journal of the partner API: route, status, duration, kept 30 days, with no personal data. Frappe's `Integration Request` keeps the data of a request and its answer, and has no duration. |
| `Commera Partner Order` | The ledger that makes one order of a request sent twice: the customer, their idempotency key, the fingerprint of the content, the answer given. The ERP's `Sales Order` has no such key, and the row outlives a deleted order. |
| `Commera Partner Warehouse` | **To settle.** Child table of one field, the warehouses an access reads stock in. ERPNext's `Production Plan Material Request Warehouse` holds the same single field. |
| `Commera Product Block` | **To settle.** Child table of a product's videos, tabs and offers. The `Website Item` has the three already (`videos`, `tabs`, `offers`), and that is where they belong. |
| `Commera Reseller Catalogue` | A catalogue a reseller made of the shop's products (PDF, Excel, CSV, Shopify): its choices, its progress, its share link, kept 30 days. A `Prepared Report` has no brand, no margin and no link for a visitor. |
| `Commera Reseller Feed` | A product feed at a secret address, of which only the hash is kept, at a reseller's own prices. The ERP publishes no feed for one customer. |
| `Commera Reseller Markup` | Child table: a reseller's margin on a product, a category or a brand. `Pricing Rule` sets what we charge; this is what the reseller charges their own customers, and it never enters our books. |
| `Commera Reseller Profile` | A reseller's brand (name, logo, colours, contact) and margins, on their catalogues only. A `Customer` says who we sell to, and is not theirs to write. |
| `Commera Return Request Item` | Child table: a delivered line, the quantity asked back and the reason. The lines of a return delivery note would book the stock before the store has said yes. |
| `Commera Return Request` | What a buyer asks to send back and what the store answered. It writes no stock, no credit note and no money; the return itself is the ERP's `Customer Return`, which only exists once the goods are counted. |
| `Commera Shop Link` | Child table: the shops a payment or delivery method is offered in. The theme's `Website Item Site` links to `Website Profile`, a doctype missing on a site without the theme, where Commera still installs: the name is text here. |
| `Commera Shop Listing` | **To settle.** Child table of one field, the shops that sell a page. `Commera Shop Link` holds the same single field, under another name. |
| `Commera Takeover Journal` | What the takeover of the former shop made and changed, document by document: read to undo it, and to know which pages leave the sale with their product. One record. It was a field of `Commera Settings`, whose date it changed at each product saved: a merchant saving them meanwhile was refused. No doctype of the ERP notes what a tool made, to undo it. |
| `Commera Trust Item` | Child table: a promise shown under the buy button, an icon and a label. Neither Frappe nor ERPNext has one; the former shop's goes with `webshop`. |
| `Gift Card Amount` | From `webshop`, with its rows. Child table: the amounts a gift card was sold for in the former shop, read once by the takeover. |
| `On Account Payment Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). It says who may pay on an invoice; the terms stay the ERP's `Payment Terms Template`. |
| `Pay at Pickup Payment Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). One switch: an order collected in store may be paid there. |
| `PayPal Gateway Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). The `PayPal Settings` of the payments app hold the user, password and signature of PayPal's former API; ours is Orders v2, with a client id, a secret and a webhook. |
| `Payrexx Gateway Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). One switch: the credentials stay in the payments app. |
| `Recommended Items` | From `webshop`, with its rows. Child table: the products a merchant shows beside another. ERPNext's `Item Alternative` says what replaces an item, not what goes with it. |
| `Reseller Catalogue Group` | From `webshop`, with its rows. Child table: the categories a reseller's catalogue may hold, in the settings of the former shop. |
| `Store Closure` | From `webshop`, with its rows. Child table: the days a store is closed, as its visitors read them. ERPNext's `Holiday List` is the staff's calendar. |
| `Store Opening Hours` | From `webshop`, with its rows. Child table: a store's hours, day by day, as its visitors and Google read them. The ERP keeps none. |
| `Swiss Post Shipping Settings` | Upstream asks each carrier for a settings doctype of its own. It names the accounts the shop uses, the size of its labels and the prices of a merchant's contract; the accounts themselves stay in `SwissPost Barcode Settings` and `SwissPost Webstamp Settings`. |
| `Transfer Before Shipping Payment Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). It says who may pay by transfer and what they read; the terms and the mode stay the ERP's. |
| `Twint Gateway Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). One switch: the credentials stay in the payments app. |
| `Wallee Gateway Settings` | Upstream asks each payment method for a settings doctype of its own (`payment_connectors`). One switch: the credentials stay in the payments app. |
| `Webshop Payment Method` | From `webshop`, with its rows. Child table: the ways to pay the former shop offered, and to whom, read by the takeover. |
| `Webshop Settings` | From `webshop`, with its values: the stock sources of the shop, its suppliers' orders, and the choices of the former shop the takeover reads. The type keeps its name, because the ERP and the theme read it. |
| `Webshop Trust Item` | From `webshop`, with its rows. Child table: the promises of the former shop, read by the takeover, which writes them as `Commera Trust Item`. |
| `Webshop Warehouse Source` | From `webshop`, with its rows. Child table: a warehouse the shop sells from, with its label, its lead time and its supplier. ERPNext's `Warehouse` says nothing of a delay or of who sees it. |
| `Website Item Tabbed Section` | From `webshop`, with its rows. Child table: the tabs of a product's page, a title and a text. |
| `Website Item Video` | From `webshop`, with its rows. Child table: a product's videos. The `Item` has no table for them. |
| `Website Item Warehouse Source` | From `webshop`, with its rows. Child table: the warehouses one product is sold from, when they are not the shop's. |
| `Website Item` | From `webshop`, with its table and its rows: what the shop says of an item, so that the `Item` of the ERP holds nothing of the shop. ERPNext gave the type to `webshop` in its version 14. |
| `Website Offer` | From `webshop`, with its rows. Child table: an offer told on a product's page. ERPNext's `Pricing Rule` changes a price; this only says something. |
