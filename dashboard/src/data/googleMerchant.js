//// Neoffice — added file (no upstream equivalent).
// What Settings → Analytics → Google Merchant reads and keeps (commera.api.admin.google_feed): shared by its line and its page.
import { ref, shallowRef } from 'vue'
import { createAdminCaller } from './adminCaller'
import { useAdminRead } from './api'
import { __ } from './translation'

export const merchantApi = createAdminCaller('google_feed.')

export const merchant = shallowRef(null)
export const merchantError = ref(null)

export async function loadMerchant() {
  const { data, error } = await merchantApi.attempt('get_google_merchant', {}, { quiet: true })
  if (data) merchant.value = data
  merchantError.value = error
}

// Every write answers with the settings as they now are.
export async function saveMerchant(method, params = {}) {
  const data = await merchantApi.call(method, params)
  if (data) merchant.value = data
  return Boolean(data)
}

export const useFeedCounts = (options = {}) => useAdminRead('google_feed.get_feed_counts', { quiet: true, ...options })

// Why the feed left a product out, in the merchant's words.
const REASONS = {
  no_image: () => __('Without a photo'),
  no_price: () => __('Without a price'),
  excluded: () => __('Left out by you'),
  second_hand: () => __('Second-hand, which you do not send'),
  gift_card: () => __('Gift cards, which Google does not take'),
  booked: () => __('Bookings, which Google does not take'),
  not_translated: () => __('Not translated yet'),
  error: () => __('Could not be read'),
}

export const reasonLabel = (reason) => (REASONS[reason] ?? REASONS.error)()
