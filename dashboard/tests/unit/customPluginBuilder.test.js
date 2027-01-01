import assert from 'node:assert/strict'
import { test } from 'node:test'
import { loadWithBoot } from '../helpers/loadWithBoot.js'

const ADMIN = { isAdmin: true, canBuildCustomPlugins: false, isMcpSettingsAvailable: false }
const BUILDER = { isAdmin: false, canBuildCustomPlugins: true, isMcpSettingsAvailable: false }
const STAFF = { isAdmin: false, canBuildCustomPlugins: false, isMcpSettingsAvailable: false }

const loadSettings = (boot) =>
  loadWithBoot('ia/settings.js', boot, {
    settingsRoute: 'export const settings = {}, openSettings = () => {}',
    cloudBilling: 'export const isCloudBillingAvailable = true',
    cloudDomains: 'export const isCloudDomainsAvailable = true',
    plugins: 'export const pluginSettingsTabs = () => []',
    //// Neoffice — what settings.js reads of ours
    neoSettingsTabs: 'export const NOT_OFFERED = ["profile", "users", "about", "commera-cloud"]; export const [GIFT_CARDS, LOYALTY, RETURNS, STOCK] = ["gift-cards", "loyalty", "returns", "stock"].map((value) => ({ value, group: "selling" }))',
    shopsTab: 'export const hasShops = false',
  })

const loadMenu = async (boot) => {
  const { useAccountMenu } = await loadWithBoot('data/account.js', boot, {
    settings: 'export const openSettings = () => {}',
    api: 'export const useMethodAction = () => ({})',
    appearancePicker: 'export const openAppearancePicker = () => {}',
    languagePicker: 'export const openLanguagePicker = () => {}',
    storefront: 'export const openStorefront = () => {}',
  })
  return useAccountMenu().map((item) => item.label)
}

//// Neoffice — upstream offers the profile to everyone: ours is Neoffice's own account, so no tab and no line of the menu
test('a builder who is no admin has the Plugins tab alone, and Settings opens on it', async () => {
  const { SETTINGS_TABS, SETTINGS_NAV_GROUPS } = await loadSettings(BUILDER)
  assert.deepEqual(SETTINGS_TABS.map((tab) => tab.value), ['plugins']) //// Neoffice
  assert.deepEqual(SETTINGS_NAV_GROUPS.map((group) => group.id), ['connections']) //// Neoffice

  const { DEFAULT_SETTINGS_TAB } = await loadWithBoot('ia/settingsRoute.js', BUILDER, {})
  assert.equal(DEFAULT_SETTINGS_TAB, 'plugins')
})

//// Neoffice — and the route of the settings leads them home (router.js)
test('other staff have no settings', async () => {
  const { SETTINGS_TABS } = await loadSettings(STAFF)
  assert.deepEqual(SETTINGS_TABS, [])
})

test('an admin keeps every tab and starts on General', async () => {
  const { SETTINGS_TABS } = await loadSettings(ADMIN)
  assert.ok(SETTINGS_TABS.length > 10)
  //// Neoffice — accounts, who may enter and upstream's own pages are not offered
  for (const value of ['profile', 'users', 'about', 'commera-cloud']) assert.ok(!SETTINGS_TABS.some((tab) => tab.value === value), value)
  const { DEFAULT_SETTINGS_TAB } = await loadWithBoot('ia/settingsRoute.js', ADMIN, {})
  assert.equal(DEFAULT_SETTINGS_TAB, 'general')
})

//// Neoffice — no « Profile », see above
test('the account menu offers Settings to an admin or a builder, and Profile to nobody', async () => {
  assert.deepEqual(await loadMenu(ADMIN), ['Settings', 'Appearance', 'Language', 'View storefront', 'Log out'])
  assert.deepEqual(await loadMenu(BUILDER), ['Settings', 'Appearance', 'Language', 'Log out'])
  assert.deepEqual(await loadMenu(STAFF), ['Appearance', 'Language', 'Log out'])
})
