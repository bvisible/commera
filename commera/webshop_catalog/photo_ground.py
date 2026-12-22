# //// Neoffice — added file (no upstream equivalent)

"""Which photos were taken on a white ground. The page draws those into its grey frame, where they would show as a
white rectangle; a photo of a room, or one already cut out, is left as it is."""

import os

import frappe
from PIL import Image

from commera.sdk.format import get_public_path, is_resizable

CACHE_KEY = "commera_white_grounds"
SAMPLE = 32
WHITE = 250
WHITE_SHARE = 0.75


def has_white_ground(path: str | None) -> bool:
	"""Read once for a file: like its reduced copies, the answer holds for as long as its address."""
	if not is_resizable(path):
		return False
	known = frappe.cache.hget(CACHE_KEY, path)
	if known is not None:
		return bool(known)
	source = get_public_path(path)
	if not os.path.isfile(source):
		return False
	try:
		with Image.open(source) as image:
			image.draft("RGB", (SAMPLE * 4, SAMPLE * 4))  # a JPEG is read at an eighth of its size
			answer = is_on_white(image)
	except (OSError, ValueError, Image.DecompressionBombError):
		answer = False
	frappe.cache.hset(CACHE_KEY, path, int(answer))
	return answer


def is_on_white(image: Image.Image) -> bool:
	"""Whether the edge of the photo is white; a product may touch one side of it."""
	small = image.convert("RGBA").resize((SAMPLE, SAMPLE), Image.Resampling.BOX)
	pixels = small.load()
	last = SAMPLE - 1
	edge = [(x, y) for x in range(SAMPLE) for y in range(SAMPLE) if x in (0, last) or y in (0, last)]
	white = sum(min(pixels[spot][:3]) >= WHITE and pixels[spot][3] == 255 for spot in edge)
	return white >= WHITE_SHARE * len(edge)
