# //// Neoffice — added file (no upstream equivalent). Counting the calls of the partner API, per key and per connection.
"""Counters in Redis, the window written before the count in one atomic call, so a dead process leaves none that never ends.
The connection counted is the LAST X-Forwarded-For entry (the one nginx appends): the first is the caller's to write."""

import frappe

PREFIX = "commera_partner_api"


def peer_ip() -> str:
	try:
		forwarded = frappe.get_request_header("X-Forwarded-For") or ""
	except (AttributeError, RuntimeError):  # no request is bound
		forwarded = ""
	entries = [part.strip() for part in forwarded.split(",") if part.strip()]
	if entries:
		return entries[-1]
	return (getattr(frappe.local, "request_ip", None) or "").strip() or "unknown"


def key_of(name: str, identity: str) -> str:
	return frappe.cache.make_key(f"{PREFIX}:{name}:{identity}")


def hit(name: str, identity: str, seconds: int) -> tuple[int, int]:
	"""Count one call of `identity` under `name`: (how many the window has seen, this one included; seconds it has left)."""
	key = key_of(name, identity)
	frappe.cache.set(key, 0, ex=seconds, nx=True)
	count = int(frappe.cache.incr(key))
	return count, max(int(frappe.cache.ttl(key) or 0), 1)


def reset(name: str, identity: str) -> None:
	frappe.cache.delete(key_of(name, identity))
