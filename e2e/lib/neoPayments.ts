// //// Neoffice — added file (no upstream equivalent): the online payment as our shop shows it.
import type { Page } from '@playwright/test';

// The checkout names what the buyer pays with, not the provider.
export const CARD = 'Credit Card';

// Without Stripe's script the card cannot be typed in the checkout: the buyer goes to Stripe's own page instead,
// which is the road these journeys play.
export function payOnTheProvidersPage(page: Page) {
	return page.route('https://js.stripe.com/**', (route) =>
		route.fulfill({ contentType: 'application/javascript', body: '' }),
	);
}
