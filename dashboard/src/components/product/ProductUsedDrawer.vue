<!-- //// Neoffice — added file (no upstream equivalent).
     A used unit put on sale from the page of the new product (design board 27). Nothing exists before the button. -->
<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Button, FormControl, toast, useFileUpload } from 'frappe-ui'
import NeoDrawer from '../neo/NeoDrawer.vue'
import { newRequestKey, trySubmit, useAdminAction, useAdminRead } from '../../data/api'
import { exactMoney, symbolFor } from '../../data/format'
import { hasPrice, priceInputs } from '../../data/product'
import { isOfKind, notOfKind } from '../../data/productMedia'
import { callListings } from '../../data/shopListings'
import { __ } from '../../data/translation'
import { usePriceText } from '../../data/priceText'
import { askConfirm } from '../../utils/confirmDialog'
import { discountOnNew, usedModels } from './usedUnit'

const props = defineProps({ product: { type: Object, required: true } })
const open = defineModel('open', { type: Boolean, required: true })
const router = useRouter()

const GRADES = [
  { value: 'Like New', title: __('Like New', null, 'Condition of a used unit'), text: __('No marks') },
  { value: 'Very Good', title: __('Very Good', null, 'Condition of a used unit'), text: __('Light marks') },
  { value: 'Good', title: __('Good', null, 'Condition of a used unit'), text: __('Visible marks') },
  { value: 'Fair', title: __('Fair', null, 'Condition of a used unit'), text: __('Damaged, it works') },
]
const GUARANTEES = [
  { value: '0', label: __('None', null, 'Guarantee') },
  { value: '3', label: __('{0} months', [3]) },
  { value: '6', label: __('{0} months', [6]) },
  { value: '12', label: __('{0} months', [12]) },
  { value: '24', label: __('{0} months', [24]) },
]

const models = computed(() => usedModels(props.product))
const blank = () => ({
  model: models.value.length === 1 ? models.value[0].item_code : '',
  grade: 'Very Good',
  defects: [],
  price: null,
  cost: null,
  guarantee: '12',
  serial: '',
  contents: [],
})
const form = reactive(blank())
const isDirty = computed(() => JSON.stringify(form) !== JSON.stringify(blank()))
const wasTried = ref(false)
let requestKey = ''

const shops = ref([])
const choices = useAdminRead('product_sheet.get_used_unit_choices', { immediate: false })
watch(open, async (isOpen) => {
  if (!isOpen) return
  Object.assign(form, blank())
  wasTried.value = false
  thing.value = ''
  requestKey = newRequestKey()
  choices.reload()
  const { data } = await callListings('get_product_shops', { item_code: props.product.id })
  shops.value = data?.shops ?? []
})
// Another press of the button after a change is another request.
watch(form, () => (requestKey = newRequestKey()))

const model = computed(() => models.value.find((each) => each.item_code === form.model))
const priceOfNew = computed(() => (model.value ? priceInputs(model.value.size).price : null))
const discount = computed(() => discountOnNew(form.price, priceOfNew.value))
const costsMore = computed(() => hasPrice(form.price) && hasPrice(priceOfNew.value) && Number(form.price) >= Number(priceOfNew.value))
const photo = computed(() => model.value?.image ?? props.product.variants[0]?.images?.[0])
const missing = computed(() => ({
  model: form.model ? '' : __('Choose which variant it is.'),
  price: hasPrice(form.price) ? '' : __('Enter a price above zero.'),
  cost: hasPrice(form.cost) ? '' : __('Enter what it cost you: it enters the stock at this value.'),
  defects: form.defects.some((defect) => defect.image && !defect.text.trim()) ? __('Say in a few words what the photo of the defect shows.') : '',
}))
const isReady = computed(() => !Object.values(missing.value).some(Boolean))
const said = (field) => (wasTried.value ? missing.value[field] : '')

const priceField = usePriceText(computed({ get: () => form.price, set: (value) => (form.price = value) }))
const costField = usePriceText(computed({ get: () => form.cost, set: (value) => (form.cost = value) }))

// The defects, each with its photo.
const { upload, isUploading } = useFileUpload()
const picker = ref(null)
let photographed = null
function choosePhoto(defect) {
  photographed = defect
  picker.value.click()
}
async function onPhotoPicked(event) {
  const [file] = event.target.files ?? []
  event.target.value = ''
  if (!file || !photographed) return
  if (!isOfKind(file, 'image')) return toast.error(notOfKind(file, 'image'))
  try {
    photographed.image = (await upload(file, { private: false })).file_url
  } catch {
    toast.error(__('Could not upload {0}', [file.name]))
  }
}
const addDefect = () => form.defects.push({ text: '', image: '' })

// What comes in the box.
const thing = ref('')
function addThing() {
  const name = thing.value.replace(/\s+/g, ' ').trim()
  if (name && !form.contents.includes(name)) form.contents.push(name)
  thing.value = ''
}

const facts = computed(() => {
  const soldIn = shops.value.filter((shop) => shop.listed).map((shop) => shop.title)
  return [
    [__('Pieces'), __('1, unique')],
    soldIn.length && [__('Shops'), soldIn.length > 3 ? __('sold in {0} of {1}', [soldIn.length, shops.value.length]) : soldIn.join(', ')],
    [__('Off the new price'), discount.value ? `${discount.value} %` : '—'],
  ].filter(Boolean)
})

const sellAction = useAdminAction('product_sheet.sell_used_unit')
const sheet = ref(null)
async function submit() {
  addThing()
  wasTried.value = true
  if (!isReady.value) {
    await nextTick()
    return sheet.value?.querySelector('[aria-invalid="true"]')?.focus()
  }
  if (sellAction.loading || isUploading.value) return
  const sold = await trySubmit(sellAction, {
    item_code: form.model,
    grade: form.grade,
    price: Number(form.price),
    cost: Number(form.cost),
    defects: form.defects.filter((defect) => defect.text.trim()),
    guarantee_months: Number(form.guarantee),
    serial_no: form.serial.trim(),
    contents: form.contents,
    request_key: requestKey,
  })
  if (!sold) return
  const unit = sellAction.data
  open.value = false
  if (unit.is_published) toast.success(__('This used unit is on sale'))
  else toast.warning(__('Created, not on sale yet. {0}', [unit.blockers.join('. ')]))
  router.push(`/products/${encodeURIComponent(unit.name)}`)
}

async function beforeClose() {
  if (!isDirty.value) return true
  return askConfirm({
    title: __('Discard this used unit?'),
    message: __('Nothing is created yet: what you typed will be lost.'),
    confirmLabel: __('Discard'),
    cancelLabel: __('Cancel'),
  })
}
async function cancel() {
  if (await beforeClose()) open.value = false
}
</script>

<template>
  <NeoDrawer v-model:open="open" :eyebrow="product.title" :title="__('Put a used unit on sale')" :before-close="beforeClose">
    <form id="used-unit" ref="sheet" novalidate @submit.prevent="submit">
      <template v-if="models.length > 1">
        <p class="neo-eyebrow neo-section !mt-0">{{ __('Which one it is') }}</p>
        <FormControl
          v-model="form.model"
          type="select"
          class="max-w-sm"
          :label="__('Variant')"
          :options="[{ label: '', value: '' }, ...models.map((each) => ({ label: each.title, value: each.item_code }))]"
          :error="said('model')"
          required
        />
      </template>

      <p id="used-grade" class="neo-eyebrow neo-section" :class="{ '!mt-0': models.length < 2 }">{{ __('Its condition') }}</p>
      <div class="neo-choices neo-choices--four" role="radiogroup" aria-labelledby="used-grade">
        <label v-for="grade in GRADES" :key="grade.value" class="neo-choice neo-choice--bare">
          <input v-model="form.grade" type="radio" name="used-grade" class="sr-only" :value="grade.value" />
          <span class="min-w-0">
            <span class="neo-line__name block">{{ grade.title }}</span>
            <span class="neo-line__meta block">{{ grade.text }}</span>
          </span>
        </label>
      </div>

      <p class="neo-eyebrow neo-section">{{ __('Its defects, with a photo') }}</p>
      <input ref="picker" type="file" accept="image/*" class="hidden" @change="onPhotoPicked" />
      <ul class="m-0 list-none p-0">
        <li v-for="(defect, index) in form.defects" :key="index" class="neo-row">
          <button
            type="button"
            class="grid size-10 shrink-0 place-content-center overflow-hidden rounded-4 border border-outline-gray-2 bg-surface-gray-2 text-ink-gray-6"
            :aria-label="defect.image ? __('Change the photo of this defect') : __('Add a photo of this defect')"
            @click="choosePhoto(defect)"
          >
            <img v-if="defect.image" :src="defect.image" alt="" class="size-10 object-cover" />
            <span v-else class="lucide-camera size-4" aria-hidden="true" />
          </button>
          <FormControl v-model="defect.text" class="min-w-0 flex-1" :placeholder="__('A 2 cm scratch on the side')" :aria-label="__('Defect {0}', [index + 1])" />
          <Button variant="ghost" icon="lucide-x" :label="__('Remove this defect')" @click="form.defects.splice(index, 1)" />
        </li>
      </ul>
      <Button class="-ms-2 mt-1.5" variant="ghost" icon-left="lucide-plus" :label="__('Add a defect')" @click="addDefect" />
      <p v-if="said('defects')" class="neo-error" role="alert">{{ said('defects') }}</p>

      <p class="neo-eyebrow neo-section">{{ __('The sale') }}</p>
      <div class="grid grid-cols-1 items-start gap-4 sm:grid-cols-2">
        <FormControl
          v-model="priceField.text"
          type="number"
          inputmode="decimal"
          :label="__('Price')"
          placeholder="0"
          :description="hasPrice(priceOfNew) ? __('New: {0}', [exactMoney(priceOfNew)]) : undefined"
          :error="said('price')"
          required
          @focusin="priceField.start"
          @focusout="priceField.stop"
        >
          <template #prefix><span class="text-base text-ink-gray-6">{{ symbolFor() }}</span></template>
          <template v-if="costsMore" #description><span class="text-ink-amber-7" role="status">{{ __('As much as the new one or more: {0}.', [exactMoney(priceOfNew)]) }}</span></template>
        </FormControl>
        <FormControl
          v-model="costField.text"
          type="number"
          inputmode="decimal"
          :label="__('It cost you')"
          placeholder="0"
          :description="__('For your stock and your margin. Never shown in the shop.')"
          :error="said('cost')"
          required
          @focusin="costField.start"
          @focusout="costField.stop"
        >
          <template #prefix><span class="text-base text-ink-gray-6">{{ symbolFor() }}</span></template>
        </FormControl>
        <FormControl v-model="form.guarantee" type="select" :label="__('Guarantee')" :options="GUARANTEES" />
        <FormControl v-if="choices.data?.serial_number" v-model="form.serial" :label="__('Serial number')" autocapitalize="off" spellcheck="false" />
      </div>

      <p id="used-contents" class="neo-eyebrow neo-section">{{ __('What is in the box') }}</p>
      <div class="neo-tagfield">
        <span v-for="(name, index) in form.contents" :key="name" class="neo-tag">
          {{ name }}
          <button type="button" class="neo-tag__cross" :aria-label="__('Remove {0}', [name])" @click="form.contents.splice(index, 1)">
            <span class="lucide-x size-3" aria-hidden="true" />
          </button>
        </span>
        <input
          v-model="thing"
          class="neo-tagfield__input"
          aria-labelledby="used-contents"
          :placeholder="form.contents.length ? '' : __('Grinder, brush, manual')"
          @keydown.enter.prevent="addThing"
          @keydown.,.prevent="addThing"
          @blur="addThing"
        />
        <button type="button" class="neo-tagfield__add" :aria-label="__('Add')" @click="addThing">
          <span class="lucide-plus size-4" aria-hidden="true" />
        </button>
      </div>

      <p class="neo-note mt-4">
        <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{{ __('The text, the brand and the specifications come from the new product. Once sold, the used unit leaves the lists by itself.') }}</span>
      </p>
    </form>
    <template #rail>
      <p class="neo-eyebrow mb-3 pe-8">{{ __('In the shop') }}</p>
      <div class="neo-usedcard">
        <div class="neo-usedcard__photo">
          <img v-if="photo" :src="photo" alt="" />
          <span v-else class="lucide-image size-6 text-ink-gray-5" aria-hidden="true" />
          <span class="neo-usedcard__badge">{{ __('Second-hand') }} · {{ GRADES.find((grade) => grade.value === form.grade).title }}</span>
        </div>
        <p class="m-0 mt-2.5 break-words text-base text-ink-gray-9">{{ product.title }}</p>
        <p class="m-0 mt-1 text-base text-ink-gray-9">
          <strong>{{ hasPrice(form.price) ? exactMoney(form.price) : '—' }}</strong>
          <span v-if="discount" class="ms-1 text-ink-gray-6">{{ __('instead of {0}', [exactMoney(priceOfNew)]) }}</span>
        </p>
      </div>
      <dl class="m-0 mt-3">
        <div v-for="[label, value] in facts" :key="label" class="neo-row justify-between">
          <dt>{{ label }}</dt>
          <dd class="m-0 min-w-0 break-words text-end">{{ value }}</dd>
        </div>
      </dl>
      <div class="mt-auto flex flex-col gap-2 pt-4">
        <Button variant="solid" theme="gray" size="md" type="submit" form="used-unit" :label="__('Put on sale')" :loading="sellAction.loading" :disabled="isUploading">
          <template #suffix><kbd class="neo-key">↵</kbd></template>
        </Button>
        <Button variant="outline" size="md" :label="__('Cancel')" @click="cancel">
          <template #suffix><kbd class="neo-key">Esc</kbd></template>
        </Button>
      </div>
    </template>
  </NeoDrawer>
</template>
