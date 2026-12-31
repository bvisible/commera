// //// Neoffice — added file (no upstream equivalent): the online payment as our shop shows it.
import type { BrowserContext } from '@playwright/test';

// The checkout names what the buyer pays with, not the provider.
export const CARD = 'Credit Card';

// Without Stripe's script the card cannot be typed in the checkout: the buyer goes to Stripe's own page instead,
// which is the road these journeys play. Every page of a journey, whoever it is of: the card one journey switches on is
// offered in all of them, and Stripe refuses the made-up key of this bench.
export function payOnTheProvidersPage(context: BrowserContext) {
	return context.route('https://js.stripe.com/**', (route) =>
		route.fulfill({ contentType: 'application/javascript', body: '' }),
	);
}
