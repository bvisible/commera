//// Neoffice — added file (no upstream equivalent)
// Frappe 16 passes every message through nh3, which writes these four characters as entities.
const CHARACTERS = {
	'&amp;': '&',
	'&lt;': '<',
	'&gt;': '>',
	'&nbsp;': '\u00a0',
};

export const ENTITIES = /&(?:amp|lt|gt|nbsp);/g;

export function read_entity(entity) {
	return CHARACTERS[entity];
}
