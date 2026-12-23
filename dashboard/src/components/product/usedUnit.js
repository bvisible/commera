//// Neoffice — added file (no upstream equivalent).
// What a used unit is a copy of, and what it takes off the new price (ProductUsedDrawer.vue).
import { PLACEHOLDER_OPTION, PLACEHOLDER_SIZE } from '../../data/product.js'

// Every thing the product sells, one of which the used unit is: { item_code, title, image, size }.
export const usedModels = (product) =>
  product.variants.flatMap((variant) =>
    variant.sizes.map((size) => ({
      item_code: size.item_code,
      title:
        [variant.option, size.size].filter((part) => part && part !== PLACEHOLDER_OPTION && part !== PLACEHOLDER_SIZE).join(' · ') || product.title,
      image: variant.images?.[0],
      size,
    })),
  )

// 40, for 89.00 in place of 149.00; 0 when it is no cheaper.
export function discountOnNew(price, priceOfNew) {
  if (!(Number(price) > 0) || !(Number(priceOfNew) > Number(price))) return 0
  return Math.round((1 - Number(price) / Number(priceOfNew)) * 100)
}
