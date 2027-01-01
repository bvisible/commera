<!-- //// Neoffice — added file (no upstream equivalent): how this fork runs on Frappe 15 and 16. -->
# Commera on Frappe 15 and Frappe 16

The `version-15` branch of this fork runs on Frappe and ERPNext 15, and on Frappe 16, from the same commit.

## How it works

- `commera/frappe15.py` holds every difference between the two versions. `commera/__init__.py` applies it at import.
- Each part first tests whether Frappe already has the feature and does nothing if it does, so Frappe 16 is untouched.
- A call site that had to change carries a `//// Neoffice` comment with the reason and the condition for removing it.
- Everything in `frappe15.py` and every such comment goes when the site runs Frappe 16.

## Install

```bash
bench get-app https://github.com/bvisible/commera --branch version-15
bench --site <site> install-app commera
```

`bwh-payments-core` is published for Python 3.14. Where it is not installed, Commera loads the MIT copy in `commera/vendor/bwh_payments_core`,
which also runs on `stripe` 11 (the client without the `v1` namespace).

## Asleep until a site switches it on

Installing Commera on a site changes nothing there until the site sets `commera_active` (site_config).
Asleep, a site sees none of Commera's hooks and web pages, runs none of its data patches, and `after_install` seeds nothing; the four shims that change Frappe 15 behaviour are inert too.
Frappe answers a page from the last installed app first, so the pages are hidden on purpose: Commera's `/`, `/404` and `/sitemap.xml` would replace the site's own.

```bash
bench --site <site> execute commera.dormant.activate     # key on, seeds fields, roles, series, patches; then bench restart
bench --site <site> execute commera.dormant.deactivate   # key off; the seeded rows stay
```

Left over while asleep: its `commera.api.*` methods answer by direct address, under their usual permissions.
Flipping the key needs a `bench restart`; `activate` and `deactivate` clear the cache themselves.

## Names that collide with other apps

Module, doctype and template names belong to a whole site, so two names Commera shares with other apps are renamed:
the module `Payment Gateways` (the `payments` app owns it) is `Commera Payment Gateways`; the doctype `Content Translation` (a theme owns it, with other fields) is `Commera Content Translation`.
The template `templates/emails/macros.html`, which the suite app imports without its app name, keeps its name: Commera's loader never answers it (`commera/neoffice_templates.py`).
After each merge of upstream, run `python3 scripts/neoffice_renames.py`; `--check` lists what came back, and `commera/tests/test_neoffice_renames.py` fails on it.

## What Frappe 15 does not have

These belong to Frappe 16 itself and have no counterpart on 15:

- Frappe Cloud settings and the cloud link.
- The desk default app: on 15 a Commera user is not sent from the desk to Commera.
- The `token_endpoint_auth_method` of an OAuth client, `Language.date_format`, desk sidebars, UTM Campaign.
- Queued rename through `Document.queue_action`, and a background-job retry run in the same process.

## Differences that stay

- Frappe 15 shows a `<script>` in a Text Editor field as inert text, where Frappe 16 removes it.
- Frappe 15 applies website redirect rules from Website Settings in no fixed order.

## Running the tests

Run each module on its own on a blank site, after `bench --site <site> execute commera.setup.testing.before_tests`.
A few tests commit rows: restore the blank site between modules, or the next module fails on columns it does not find.

```bash
bench --site <site> run-tests --module commera.tests.test_naming
```
