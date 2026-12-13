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

`bwh-payments-core` declares Python 3.14 and a recent `stripe`. On Python 3.12 install it with `--ignore-requires-python`.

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

Run each module on its own on a blank site, after `bench --site <site> execute commera.install.before_tests`.
A few tests commit rows: restore the blank site between modules, or the next module fails on columns it does not find.

```bash
bench --site <site> run-tests --module commera.tests.test_naming
```
