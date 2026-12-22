// //// Neoffice — added file (no upstream equivalent).
import type { Page } from '@playwright/test';

// Upstream has an « Import » button beside « Add product »; here it is in the menu joined to « + Create ».
export async function openProductImport(page: Page) {
	await page
		.locator('.neo-split')
		.getByRole('button', { name: 'More actions' })
		.click();
	await page.getByRole('menuitem', { name: 'Import products' }).click();
}
