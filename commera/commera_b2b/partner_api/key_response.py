# //// Neoffice — added file (no upstream equivalent): the answer that makes an API key is never stored.
"""The answer of `create_partner_key` carries the secret of a key, once. No browser, proxy or CDN keeps it."""

KEY_METHOD = ".partner_api.create_partner_key"


def keep_a_key_out_of_caches(response, request):
	"""after_request hook: the answer that makes a key is `no-store`, over the v1 and the v2 API."""
	if request.method == "POST" and request.path.rstrip("/").endswith(KEY_METHOD):
		response.headers["Cache-Control"] = "no-store"
