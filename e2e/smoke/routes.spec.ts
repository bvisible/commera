import { expect, realProblems, test } from '../lib/fixtures';

const ROUTES = [
	['/', 'Your store is'],
	['/orders', 'To ship'],
	['/products', 'Add product'],
	['/collections', 'Create collection'],
	['/attributes', 'New option'],
	['/inventory', 'Add stock'],
	['/inventory/adjustments', 'Reason'],
	['/pricing', 'Edit prices'],
	['/discounts', 'Create discount'],
	['/customers', 'Customer since'],
	['/reviews', 'Submitted'],
	// //// Neoffice — these screens say their figures are the website's (commit 5e418f90).
	['/analytics/revenue', 'What your website earned'],
	['/analytics/inventory', 'What your website products are worth'],
	['/analytics/storefront', 'Who reaches the store'],
	['/storefront/theme', 'Built with sections'],
	['/storefront/menus', 'Create menu'],
	['/storefront/translations', 'Add language'],
	['/storefront/pages', 'Create page'],
	['/settings', 'Manage your settings'],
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
