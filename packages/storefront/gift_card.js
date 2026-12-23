//// Neoffice — added file (no upstream equivalent)
import { get } from './request.js';

// The parts of the drawn card that change with its amount (commera/api/storefront/neo_gift_card.py).
export async function get_frame(amount, currency) {
	return get('neo_gift_card.get_frame', { amount, currency });
}
