<!-- //// Neoffice — added file (no upstream equivalent) -->
# Vendored browser libraries (Alpine.js, Embla, Chart.js)

Upstream keeps these in `public/js/vendor/`. A web server that denies every URL holding `/vendor/` (the
standard hardening rule for PHP projects, and the one in our instances' vhost) answers 403 for them, so
Alpine never starts and the whole storefront loses its interactions.

The files are the same, renamed to `public/js/lib/`. On an upstream merge, git follows the rename; a new
reference to `js/vendor/` coming from upstream must be pointed at `js/lib/` again.
