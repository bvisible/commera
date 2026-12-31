import {
	type BrowserContext,
	type Page,
	type Response, // //// Neoffice
	test as base,
} from '@playwright/test';
import { payOnTheProvidersPage } from './neoPayments'; // //// Neoffice

export const openedContexts = new Set<BrowserContext>();

export async function blockTelemetry(context: BrowserContext) {
	await context.route(/^https:\/\/pulse\.m\.frappe\.cloud\//, (route) =>
		route.fulfill({ contentType: 'text/javascript', body: '' }),
	);
	await payOnTheProvidersPage(context); // //// Neoffice — no journey reaches Stripe's own form of the card
}

// //// Neoffice — added function: a page drawn in a frame (the picture of a shop) asks beside the page under test.
function asked_by(page: Page, response: Response) {
	const request = response.request();
	if (request.isNavigationRequest() || request.serviceWorker()) return '';
	const frame = request.frame();
	return frame === page.mainFrame() ? '' : ` (asked by ${frame.url()})`;
}

export function watchPage(page: Page, problems: string[]) {
	page.on('console', (message) => {
		if (message.type() === 'error') problems.push(`CONSOLE: ${message.text()}`);
	});
	page.on('pageerror', (error) => problems.push(`PAGEERROR: ${error.message}`));
	page.on('requestfailed', (request) => {
		problems.push(`REQFAIL: ${request.url()} ${request.failure()?.errorText}`);
	});
	page.on('response', (response) => {
		if (response.status() >= 400)
			problems.push(
				`HTTP ${response.status()}: ${response.url()}${asked_by(page, response)}`, // //// Neoffice
			);
	});
}

const KNOWN_PROBLEMS = ['favicon'];

// //// Neoffice — this bench holds neither nora nor neoffice_theme, which every Neoffice server has: the dashboard asks
// //// nora for its search bar, and the site's header falls back to the theme's logo. Both are refused here only.
const ABSENT_ON_THIS_BENCH = [
	'/api/v2/method/nora.api.spa_assets.shell_bar_assets',
	'/assets/neoffice_theme/images/neoffice_logo.svg',
	// //// Neoffice — the design system's fonts are served by neoffice_theme, absent on this bench only.
	'/assets/neoffice_theme/fonts/',
];

// //// Neoffice — added function: for a check that reads the raw problems, not realProblems.
export function isAbsentOnThisBench(problem: string) {
	return ABSENT_ON_THIS_BENCH.some((needle) => problem.includes(needle));
}

export function realProblems(problems: string[]) {
	return [...new Set(problems)].filter(
		(entry) =>
			!KNOWN_PROBLEMS.some((needle) => entry.includes(needle)) &&
			// //// Neoffice
			!isAbsentOnThisBench(entry) &&
			!entry.startsWith('CONSOLE: Failed to load resource') &&
			!(entry.startsWith('REQFAIL: ') && entry.endsWith('net::ERR_ABORTED')),
	);
}

export const test = base.extend<{
	problems: string[];
	closeOpenedContexts: undefined;
}>({
	context: async ({ context }, use) => {
		await blockTelemetry(context);
		await use(context);
	},
	problems: async ({ page }, use) => {
		const problems: string[] = [];
		watchPage(page, problems);
		await use(problems);
	},
	// A video is only written once its context closes.
	closeOpenedContexts: [
		// biome-ignore lint/correctness/noEmptyPattern: Playwright reads fixture names from this pattern.
		async ({}, use) => {
			const openedBefore = new Set(openedContexts);
			await use(undefined);
			for (const context of openedContexts) {
				if (openedBefore.has(context)) continue;
				openedContexts.delete(context);
				await context.close();
			}
		},
		{ auto: true },
	],
});

export { expect } from '@playwright/test';
