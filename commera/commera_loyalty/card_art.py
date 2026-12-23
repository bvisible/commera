# //// Neoffice — added file (no upstream equivalent). The drawing of the shop's gift card, an SVG.
"""One drawing for every place the card shows: the page that sells it, the account, the order, the e-mail, the sheet to
print. It answers to the amount, and its ground is computed so that the logo and the text always read."""

import math
import re
import textwrap
from html import escape

INK, WHITE = "#161616", "#FFFFFF"
RIBBON, WAVES, CONFETTI, PHOTO = MODELS = ("Ribbon", "Waves", "Confetti", "Photo")
WIDTH, HEIGHT = 640, 400
FULL_CONTRAST, ENOUGH_CONTRAST = 4.5, 3
# The drawing is smallest at the first amount and fully open at the second.
SMALLEST, LARGEST = 10, 500
NUMBER = re.compile(r"\d(?:[\d.,'’\s\u00a0\u202f]*\d)?")  # noqa: RUF001


# Colour


def rgb(colour: str) -> list[int]:
	return [int(colour[index : index + 2], 16) for index in (1, 3, 5)]


def mix(colour: str, other: str, share: float) -> str:
	parts = (a + (b - a) * share for a, b in zip(rgb(colour), rgb(other), strict=True))
	return "#" + "".join(f"{int(min(max(part, 0), 255) + 0.5):02x}" for part in parts)


def luminance(colour: str) -> float:
	red, green, blue = (
		part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4
		for part in (value / 255 for value in rgb(colour))
	)
	return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(colour: str, other: str) -> float:
	low, high = sorted((luminance(colour), luminance(other)))
	return (high + 0.05) / (low + 0.05)


def reads(ground: str, marks: list[str], enough: float) -> bool:
	return all(contrast(ground, mark) >= enough for mark in marks)


def get_ground(brand: str, marks: list[str]) -> tuple[str, str, str | None]:
	"""(ground, why, plate): the colour of the shop where its logo reads on it, else a pale tint, else a deeper one,
	else the colour with the logo on a plate. A logo is never recoloured."""
	if reads(brand, marks, FULL_CONTRAST):
		return brand, "brand", None
	pale = mix(brand, WHITE, 0.84)
	if reads(pale, marks, ENOUGH_CONTRAST):
		return pale, "pale", None
	deep = brand
	for _step in range(40):
		deep = mix(deep, INK, 0.05)
		if reads(deep, marks, FULL_CONTRAST):
			return deep, "deep", None
	return brand, "plate", WHITE if reads(WHITE, marks, 2) else INK


def get_palette(brand: str, marks: list[str]) -> dict:
	"""Every colour of the card. `marks`: the colours of the logo, none for a logo that brings its own ground."""
	ground, why, plate = get_ground(brand, marks)
	while max(contrast(ground, WHITE), contrast(ground, INK)) < 4.6:
		ground = mix(ground, INK, 0.04)
	deep = mix(brand, INK, 0.45)
	plain = WHITE if contrast(ground, WHITE) >= contrast(ground, INK) else INK
	ink = deep if contrast(ground, deep) >= 7 else plain
	colours = {"ground": ground, "ink": ink, "plate": plate, "why": why}
	if why == "pale" and luminance(ground) > 0.62:
		shade = mix(brand, INK, 0.24)
		return colours | {
			"soft": mix(brand, WHITE, 0.72),
			"mid": mix(brand, WHITE, 0.42),
			"strong": brand,
			"shade": shade,
		}
	if ink == WHITE:
		strong = mix(ground, WHITE, 0.84)
		tones = {"soft": mix(ground, INK, 0.13), "mid": mix(ground, WHITE, 0.2), "strong": strong}
		return colours | tones | {"shade": mix(strong, ground, 0.24)}
	strong = mix(ground, INK, 0.86)
	tones = {"soft": mix(ground, WHITE, 0.3), "mid": mix(ground, INK, 0.14), "strong": strong}
	return colours | tones | {"shade": mix(strong, INK, 0.24)}


# The models. `alive` draws the pieces a larger amount would show too, at no size: the page grows them.


def get_openness(amount: float) -> float:
	"""0 for the smallest amount, 1 for the largest, in equal steps each time the amount doubles."""
	share = math.log2(max(amount, SMALLEST) / SMALLEST) / math.log2(LARGEST / SMALLEST)
	return min(max(share, 0), 1)


def number(value: float) -> str:
	return f"{value:.2f}".rstrip("0").rstrip(".")


LOOP = (
	'<path d="M0 0C-22-52-92-86-128-58-158-34-120 12 0 6Z" fill="{strong}"/>'
	'<path d="M-8-2C-32-34-84-58-106-42-122-26-84 2-8 2Z" fill="{shade}"/>'
)
TAIL = (
	'<path d="M-4 4C-22 34-56 64-78 112L-46 104-34 132C-16 88 2 48 10 8Z" fill="{strong}"/>'
	'<path d="M-4 4C-14 34-34 74-46 104L-34 132C-16 88 2 48 10 8Z" fill="{shade}" opacity=".55"/>'
)
MIRRORED = '<g transform="scale(-1 1)">{}</g>'
KNOT = (478, 182)


def draw_ribbon(colours: dict, amount: float, alive: bool) -> str:
	open_by = get_openness(amount)
	half, scale = 10 + open_by * 13, 0.78 + open_by * 0.36
	x, y = KNOT
	loop, tail = LOOP.format(**colours), TAIL.format(**colours)
	seams = " ".join(
		(
			f"M{number(x - half + 3.5)} 0V{HEIGHT}",
			f"M{number(x + half - 3.5)} 0V{HEIGHT}",
			f"M0 {number(y - half + 3.5)}H{WIDTH}",
			f"M0 {number(y + half - 3.5)}H{WIDTH}",
		)
	)
	# From about CHF 110 on, the bow takes two more loops.
	more = max(0, (open_by - 0.62) / 0.38)
	small = 0.56 + more * 0.26 if more else 0
	crown = ""
	if more or alive:
		turned = f'<g transform="rotate(38) scale({number(small)})">{loop}</g>'
		crown = turned + MIRRORED.format(turned)
	return (
		f'<rect x="{number(x - half)}" y="0" width="{number(2 * half)}" height="{HEIGHT}" fill="{colours["strong"]}"/>'
		f'<rect x="0" y="{number(y - half)}" width="{WIDTH}" height="{number(2 * half)}" fill="{colours["strong"]}"/>'
		f'<path d="{seams}" stroke="{colours["shade"]}" stroke-width="1.6" opacity=".55"/>'
		f'<g transform="translate({x} {y}) scale({number(scale)})">{tail}{MIRRORED.format(tail)}{crown}'
		f"{loop}{MIRRORED.format(loop)}"
		f'<rect x="-17" y="-19" width="34" height="37" rx="11" fill="{colours["strong"]}" stroke="{colours["shade"]}"'
		' stroke-width="2"/></g>'
	)


def draw_waves(colours: dict, amount: float, alive: bool) -> str:
	rings = 1.6 + get_openness(amount) * 5
	drawn = []
	for ring in range(7 if alive else math.ceil(rings), 0, -1):
		grown = min(1, rings - ring + 1)
		radius = 74 + 42 * (ring - 2 + grown) if grown > 0 else 0
		tone = mix(colours["strong"], colours["soft"], min(1, 0.02 + (ring - 1) / 7 * 1.18))
		drawn.append(f'<circle cx="{WIDTH}" cy="0" r="{number(radius)}" fill="{tone}"/>')
	return "".join(drawn)


def seeded(seed: int):
	"""The same scatter on every card, whatever draws it."""
	while True:
		seed = seed * 16807 % 2147483647
		yield seed / 2147483647


PIECES = (
	(0.42, '<rect x="-5" y="-11" width="10" height="22" rx="2.5" fill="{0}"/>'),
	(0.72, '<circle r="6.5" fill="{0}"/>'),
	(
		0.88,
		'<path d="M-14 6C-8-10-2 14 4-2 8-12 12-6 15-8" fill="none" stroke="{0}" stroke-width="4.4" stroke-linecap="round"/>',
	),
	(1, '<path d="M0-10 3-3 10-3 4 2 6 9 0 5-6 9-4 2-10-3-3-3Z" fill="{0}"/>'),
)
FEWEST_PIECES, MOST_PIECES = 16, 108


def draw_confetti(colours: dict, amount: float, alive: bool) -> str:
	shown = round(FEWEST_PIECES + get_openness(amount) * (MOST_PIECES - FEWEST_PIECES))
	chance = seeded(4711)
	strong = colours["strong"]
	tones = (strong, colours["mid"], mix(strong, colours["ground"], 0.4), strong)
	drawn = []
	while len(drawn) < (MOST_PIECES if alive else shown):
		x, y = 652 - 350 * next(chance) ** 1.25, HEIGHT * next(chance)
		kind, turn, scale = next(chance), next(chance) * 360, 0.7 + next(chance) * 0.8
		tone = tones[int(next(chance) * 4)]
		if (x < 400 and y < 116) or (x < 420 and y > 232):
			continue  # the logo and the amount stay clear
		scale = scale if len(drawn) < shown else 0
		piece = next(shape for upto, shape in PIECES if kind < upto).format(tone)
		drawn.append(
			f'<g transform="translate({x:.1f} {y:.1f}) rotate({turn:.0f}) scale({scale:.2f})">{piece}</g>'
		)
	return "".join(drawn)


def get_picture(picture: dict, light: bool) -> str:
	return (picture.get("small_href") if light else None) or picture["href"]


def draw_photo(colours: dict, photo: str, uid: str) -> str:
	edge = "M396 0C352 120 352 280 396 400"
	return (
		f'<clipPath id="{uid}p"><path d="{edge}H{WIDTH}V0Z"/></clipPath><g clip-path="url(#{uid}p)">'
		f'<image href="{escape(photo)}" x="340" y="0" width="300" height="{HEIGHT}" preserveAspectRatio="xMidYMid slice"/>'
		f'</g><path d="{edge}" fill="none" stroke="{colours["strong"]}" stroke-width="5"/>'
	)


# The logo and the words


def draw_name(name: str, room: float, colour: str) -> str:
	"""On one line, or two for a long name; what still does not fit ends with an ellipsis."""
	if not name:
		return ""
	lines = [name]
	if len(name) > 22:
		lines = textwrap.wrap(name, max(20, math.ceil(len(name) * 0.55)))[:2]
		lines = [textwrap.shorten(line, 28, placeholder="…") if " " in line else line[:28] for line in lines]
	size = min(32 if len(lines) == 1 else 26, room / max(map(len, lines), default=1) / 0.54)
	spans = "".join(
		f'<tspan x="40" y="{number(38 + size * (0.95 + 1.2 * index))}">{escape(line)}</tspan>'
		for index, line in enumerate(lines)
	)
	return f'<text font-size="{number(size)}" font-weight="600" letter-spacing="-.6" fill="{colour}">{spans}</text>'


def draw_logo(look: dict, colours: dict, light: bool) -> str:
	"""The logo at its own proportions, or the name of the shop. A wide logo is given a low, long place."""
	room = 322 if look["model"] == PHOTO else 340
	logo = look.get("logo")
	if not logo:
		return draw_name(look["name"], room, colours["ink"])
	ratio = logo["width"] / logo["height"]
	height = min(max((15000 / ratio) ** 0.5, 40), 88)
	width = min(height * ratio, room)
	height = width / ratio
	plate, colour = "", logo.get("plate") or colours["plate"]
	x, y = 40, 36
	if colour:
		x, y = 44, 40
		plate = f'<rect x="26" y="26" width="{number(width + 36)}" height="{number(height + 28)}" rx="12" fill="{colour}"/>'
	return (
		f'{plate}<image href="{escape(get_picture(logo, light))}" x="{x}" y="{y}" width="{number(width)}" height="{number(height)}"'
		' preserveAspectRatio="xMinYMin meet"/>'
	)


def draw_amount(money: str, colour: str) -> str:
	"""The figure large, its currency small, on whichever side the shop writes it."""
	found = NUMBER.search(money)
	if not found:
		return f'<text x="40" y="354" font-size="44" font-weight="600" fill="{colour}">{escape(money)}</text>'
	before, figure, after = money[: found.start()], found[0], money[found.end() :]
	# The amount stops before the tails of the bow, its currency included.
	size = min(64, (330 - 17 * len(before + after)) / (0.56 * len(figure)))
	unit = '<tspan font-size="30" font-weight="500" letter-spacing="0">{}</tspan>'
	return (
		f'<text x="40" y="354" font-size="{number(size)}" font-weight="600" letter-spacing="-2.2" fill="{colour}"'
		' xml:space="preserve">'
		f"{unit.format(escape(before)) if before else ''}<tspan data-figure=\"\">{escape(figure)}</tspan>"
		f"{unit.format(escape(after)) if after else ''}</text>"
	)


def draw_words(amount: float, money: str, label: str, colour: str, small: bool) -> str:
	if small and amount:
		figure = number(amount)
		size = min(112, 330 / (0.6 * len(figure)))
		return (
			f'<text x="38" y="356" font-size="{number(size)}" font-weight="600" letter-spacing="-5" fill="{colour}">'
			f"{figure}</text>"
		)
	if not amount:
		size = min(54, 540 / (0.56 * max(len(label), 1)))
		return (
			f'<text x="38" y="350" font-size="{number(size)}" font-weight="600" letter-spacing="-1.8"'
			f' fill="{colour}">{escape(label)}</text>'
		)
	name = f'<text x="40" y="288" font-size="22" font-weight="500" fill="{colour}">{escape(label)}</text>'
	return name + draw_amount(money, colour)


def get_title(look: dict, amount: float, money: str, label: str) -> str:
	return ", ".join(part for part in (f"{label} {look['name']}".strip(), money if amount else "") if part)


def draw_model(look: dict, colours: dict, amount: float, alive: bool) -> str:
	"""What answers to the amount. Nothing for a photo, which stays the same."""
	if look["model"] == PHOTO:
		return ""
	draw = {WAVES: draw_waves, CONFETTI: draw_confetti}.get(look["model"], draw_ribbon)
	return draw(colours, amount or 50, alive)


def draw_frame(look: dict, amount: float, money: str, label: str) -> dict:
	"""The parts of a live card that change with its amount: the page goes from one frame to the next (gift_card.js)."""
	colours = get_palette(look["colour"], look.get("marks") or [])
	return {
		"amount": amount,
		"title": get_title(look, amount, money, label),
		"drawing": draw_model(look, colours, amount, alive=True),
		"words": draw_words(amount, money, label, colours["ink"], small=False),
	}


def draw_card(
	look: dict,
	amount: float,
	money: str,
	label: str,
	*,
	uid: str = "gift",
	small: bool = False,
	light: bool = False,
	alive: bool = False,
	font: str = "inherit",
) -> str:
	"""The card of `look` (card_look.py) worth `amount`. `small`: a thumbnail, whose words are the amount alone.
	`light`: with a thumbnail's pictures, on a page of many cards. `uid` tells two cards of one page apart."""
	light = light or small
	colours = get_palette(look["colour"], look.get("marks") or [])
	photo = draw_photo(colours, get_picture(look["photo"], light), uid) if look["model"] == PHOTO else ""
	return (
		f'<svg xmlns="http://www.w3.org/2000/svg" class="gift-card" viewBox="0 0 {WIDTH} {HEIGHT}" role="img"'
		f' aria-label="{escape(get_title(look, amount, money, label))}" font-family="{escape(font)}">'
		f'<defs><clipPath id="{uid}c"><rect width="{WIDTH}" height="{HEIGHT}" rx="30"/></clipPath>'
		f'<linearGradient id="{uid}l" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".16"/>'
		'<stop offset=".5" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".07"/>'
		f'</linearGradient></defs><g clip-path="url(#{uid}c)">'
		f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{colours["ground"]}"/>{photo}'
		f'<g data-drawing="">{draw_model(look, colours, amount, alive)}</g>'
		f'<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#{uid}l)"/>{draw_logo(look, colours, light)}'
		f'<g data-words="">{draw_words(amount, money, label, colours["ink"], small)}</g></g>'
		f'<rect x=".75" y=".75" width="{WIDTH - 1.5}" height="{HEIGHT - 1.5}" rx="29.5" fill="none" stroke="#000"'
		' stroke-opacity=".09" stroke-width="1.5"/></svg>'
	)
