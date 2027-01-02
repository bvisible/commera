//// Neoffice — added file (no upstream equivalent)
// One fall of confetti for an order: components/display/Confetti.jsx of our design system, its ink in the shop's colour.

const CONFETTI_PIECES = 120;
// null: the colour of the shop.
const CONFETTI_COLOURS = [
	'#F55D1A',
	'#AA3700',
	null,
	'#C2723F',
	'#F3C7A6',
	'#E8DFD3',
];

function make_confetti_piece(index) {
	const piece = document.createElement('span');
	const colour = CONFETTI_COLOURS[index % CONFETTI_COLOURS.length];
	const is_round = index % 5 === 0;
	const width = 6 + Math.random() * 5;
	if (!colour) piece.className = 'bg-brand';
	Object.assign(piece.style, {
		position: 'absolute',
		top: '0',
		left: `${Math.random() * 100}%`,
		width: `${width}px`,
		height: `${is_round ? width : 9 + Math.random() * 7}px`,
		borderRadius: is_round ? '50%' : '2px',
		...(colour && { background: colour }),
	});
	return piece;
}

function drop_confetti_piece(piece) {
	const drift = (Math.random() - 0.5) * 30;
	const turn = (Math.random() - 0.5) * 1440;
	const end = `translate3d(${drift}vw, 108vh, 0) rotate(${turn}deg)`;
	return piece.animate(
		[
			{ transform: 'translate3d(0, -12vh, 0) rotate(0deg)', opacity: 1 },
			{ opacity: 1, offset: 0.85 },
			{ transform: end, opacity: 0 },
		],
		{
			duration: 2600 + Math.random() * 1800,
			delay: Math.random() * 700,
			easing: 'cubic-bezier(.2, .6, .4, 1)',
			fill: 'both',
		},
	).finished;
}

// A page opened again, or reloaded, thanks in words alone.
function is_first_thanks(order) {
	const key = `commera-confetti:${order}`;
	try {
		if (sessionStorage.getItem(key)) return false;
		sessionStorage.setItem(key, '1');
	} catch {
		// No storage in this browser: the confetti falls at each opening.
	}
	return true;
}

function neo_confetti(order) {
	return {
		async init() {
			if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
			if (!is_first_thanks(order || location.search)) return;
			const layer = document.createElement('div');
			layer.setAttribute('aria-hidden', 'true');
			layer.dataset.confetti = '';
			Object.assign(layer.style, {
				position: 'fixed',
				inset: '0',
				zIndex: '50',
				overflow: 'hidden',
				pointerEvents: 'none',
			});
			const pieces = Array.from({ length: CONFETTI_PIECES }, (_, index) =>
				make_confetti_piece(index),
			);
			layer.append(...pieces);
			document.body.append(layer);
			await Promise.allSettled(pieces.map(drop_confetti_piece));
			layer.remove();
		},
	};
}
