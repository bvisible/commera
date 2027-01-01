import { expect, realProblems, test } from '../lib/fixtures';

const ROUTES = [
	// //// Neoffice — an open shop reads « Your shop is open » here (data/home.js), upstream's « Your store is live »
	['/', /Your (store|shop) is/],
	['/orders', 'To ship'],
	// //// Neoffice — the button reads « Create » here, a word the menu shows too: the list's own column says it is drawn.
	['/products', 'Public price'],
	['/collections', 'Create collection'],
	['/attributes', 'New option'],
	['/inventory', 'Select items to add stock'],
	['/inventory/adjustments', 'Reason'],
	['/pricing', 'Edit prices'],
	['/discounts', 'Create discount'],
	['/gift-cards', 'Create a card'], // //// Neoffice — our page of the cards
	['/customers', 'Newest customers'],
	['/reviews', 'Unpublished'],
	// //// Neoffice — the three reports are the dashboard's own screens, never Insights dashboards
	['/analytics/sales', 'Order value includes unconfirmed orders'],
	['/analytics/inventory', 'Sales over 30 days'],
	['/analytics/storefront', 'Who reaches the store'],
	['/storefront/theme', 'Current theme'],
	// //// Neoffice — upstream's /storefront/menus is retired here (checked at the end of this file)
	['/storefront/translations', 'Add language'],
	// //// Neoffice — upstream's /storefront/pages is retired here too
	// //// Neoffice — settings are a page here, not upstream's dialog: the first part's own sentence says it is drawn.
	['/settings', 'How your storefront names itself'],
] as const;

test.describe('every dashboard route renders', () => {
	for (const [route, marker] of ROUTES) {
		test(route, async ({ page, problems }) => {
			await page.goto(`/commera${route}`);
			await expect(page.locator('body')).toContainText(marker);
			await page.waitForLoadState('networkidle');
			expect(realProblems(problems)).toEqual([]);
		});
	}
});

// //// Neoffice — the shop's menus and information pages are the site's: the old addresses lead to the site editor
// //// (dashboard/src/router.js), so upstream's two screens are not in the list above.
test.describe('the retired menu and page screens', () => {
	for (const [route, target] of [
		['/storefront/menus', '/commera/storefront/site/menus'],
		['/storefront/pages', '/commera/storefront/site/pages'],
	] as const) {
		test(route, async ({ page }) => {
			await page.goto(`/commera${route}`);
			await expect(page).toHaveURL(new RegExp(target));
		});
	}
});
