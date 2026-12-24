# Commera — agent router

ERPNext e-commerce app: Jinja + Tailwind + Alpine storefront (`commera/`, `packages/storefront/`), Vue 3 + `frappe-ui` merchant dashboard (`dashboard/`), and plugin build kit (`packages/plugin-kit/`).

## Verification commands

- Policy & AST rules: `python3 scripts/check_repo_rules.py && python3 -m unittest scripts/test_check_repo_rules.py`
- Comment length (max 2 lines): `python3 scripts/check_comment_length.py <files>`
<!-- //// Neoffice — two guards of the fork, run by .github/workflows/neoffice-guards.yml. -->
- Weight on upstream's files, and the reason of each doctype of ours (`NEOFFICE_OWN_DOCTYPES.md`): `python3 scripts/neoffice_guards.py check`; after an upstream merge, `record`
- Dashboard unit tests: `npm --prefix dashboard run test:unit`
- Storefront JS tests: `node --test packages/storefront/test/*.test.js`
- Dashboard build (required before browser/e2e verification): `npm --prefix dashboard run build`
- Missing Arabic translations: `bench commera check-translations` (`commera/translations/ar.csv`)
<!-- //// Neoffice — French, German and Italian are PO files (`commera/locale/<lang>.po`), checked the same way. -->
- Missing French, German or Italian translations: `bench commera check-translations --lang fr|de|it` (`commera/locale/<lang>.po`, from `commera/locale/main.pot`)

## Domain pointers (read only when touching that area)

- **Dashboard (`dashboard/src/`)**: read `dashboard/CLAUDE.md`. Key helpers: `useAdminRead`/`useAdminAction` (`dashboard/src/data/api.js`), `createAdminCaller` (`dashboard/src/data/adminCaller.js`), `errorMessage` (`dashboard/src/data/errors.js`), `useSettingsAutosave`.
<!-- //// Neoffice — upstream's reports are Insights dashboards (a workbook in `commera_ecommerce/insights_workbook/`): not taken, the dashboard draws its own. -->
- **PR review rules & method**: `.github/review/rules.md` and `.github/review/method.md`.
- **Storefront localization & RTL themes**: `docs/themes/localization.md` (`_()`, `url()`, `switch_url()`, `commera.format.*`, logical CSS).
- **Playwright e2e devbox runbook**: `e2e/README.md`.
- **Dashboard plugin kit (`@commera/plugin-kit`)**: `packages/plugin-kit/README.md` (contract enforced at build time).
- **Builder toolbar plugin (`commera/builder_plugin/`)**: `commera/builder_plugin/README.md` (`yarn build:builder_plugin`; Builder's CSS loads after the plugin's, so editor utilities override responsive classes).
- **Currency-sign font (`commera/public/fonts/currency-signs/`)**: `commera/public/fonts/currency-signs/README.md` (U+20C1/U+20C3 only; never reuse U+FDFC).
- **Marketing website (`website/`, commera.app)**: Astro site that Netlify deploys from `develop`. Read `website/README.md` (changelog entries) and `website/DESIGN.md`; agents use `website/.agents/skills/commera-design/SKILL.md`.
- **In-app merchant AI skills (Frappe Flow runtime assets)**: `skills/commera/SKILL.md`, and `skills/commera-themes/SKILL.md` for themes kept in Desk (tested by `commera/tests/test_flow_skill.py`).

## Writing style

- **Use the Oxford comma everywhere**: write "code, database, and files", not "code, database and files". This covers website copy, app text, docs, changelogs, commits, and PRs. When you edit a translated string, update its key in `commera/translations/ar.csv` too.

## Irreducible ADRs & external ops boundaries

- **Never commit plans, archives, or PR screenshots**: Track work in GitHub issues and attach screenshots in PR descriptions (`scripts/check_repo_rules.py` blocks `docs/implementation/media/`, `plans/`, `archives/`, `*-plan.md`, root PDFs/images).
<!-- //// Neoffice — upstream puts its shop fields on the Item; ours is the item of an ERP that also runs without a shop. -->
- **The Item belongs to the ERP: no field of the shop on it, ever.** What the shop says of a product (texts, films, tabs, offers, price on request, Google) is a field of its `Website Item`, declared in `commera/webshop_catalog/fields.py`, read and written through `commera/webshop_catalog/shop_sheet.py`. `leave_item_alone` (`commera/webshop_catalog/item_fields.py`) drops any field declared for the Item, upstream's too, and `commera/tests/test_item_fields.py` fails when one is written. No place for it on the Website Item? Ask before adding a field.
<!-- //// Neoffice — upstream keeps a discount engine of its own beside ERPNext; ours are ERPNext's records. -->
- **A shop discount is an ERPNext Pricing Rule** (`custom_applied_by_shop`, `commera/discounts/records.py`), its codes are Coupon Codes. ERPNext's own matcher cannot combine or choose between coupon rules (`MultiplePricingRuleConflict`), so such a rule carries `condition = "0"`, which ERPNext skips, and `commera/discounts/pricing.py` applies it to carts and desk documents. Never add a second discount record.
- **Payment gateways (`bwh_payments_core`)**: Connectors live in external repo `bwhtech/bwh_payments_core`, must be released to PyPI and pinned in `pyproject.toml`. Never install legacy `bwh_payments` alongside Commera (duplicate DocTypes), and never rename a gateway `label` after live use.
- **Demo site rebuild order**: Run `bench --site <site> migrate` *before* `commera.install_store_demo.install_store_demo` (`Shop Theme` records sync on migrate, not `install-app`). `MandatoryError: [Item Group, ...]: custom_displayname` during ERPNext setup wizard is expected noise.
- **Meta analytics `/stats` external boundary**: Meta Graph `/stats` requires the pixel linked to an ad account assigned to the token's system user; dataset-only assignment reads the pixel node but never `/stats`.
<!-- //// Neoffice — the workspace hook is ours (`builder_agent_workspace`; upstream's `builder_agent_tools` hook is not shipped here, see NEOFFICE_FORK_MARKERS.md); both need Builder develop. -->
- **Frappe Builder themes**: Requires `frappe/builder` develop (`builder_page_data`, `builder_agent_context`); `CommeraWorkspace` (`builder_agent_workspace`) and Bob's store tools need it too: release 1.40.x ignores the agent hooks, so Bob refuses to build theme pages. Design tokens in Builder are site-wide, so prefix them with the theme slug.
