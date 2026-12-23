<!-- //// Neoffice — added file (no upstream equivalent).
     One line of the Swiss Post card, opened (SwissPostCard.vue): an account, the prices or the size of the labels. A secret is
     never read back: a field left empty keeps what is stored. -->
<script setup>
import { computed, reactive, ref } from 'vue'
import { Button, FormControl, SettingsBody, toast } from 'frappe-ui'
import SettingsConfigHeader from './SettingsConfigHeader.vue'
import { useSwissPost } from '../../data/swissPost'
import { errorMessage } from '../../data/errors'
import { bareMoney } from '../../data/format'
import { __ } from '../../data/translation'

const props = defineProps({ part: { type: String, required: true } })
const emit = defineEmits(['back'])

const { card, loading, change } = useSwissPost()
const formId = 'swiss-post-form'
const account = computed(() => (['parcel', 'stamp'].includes(props.part) ? card.value[props.part] : null))
const kept = computed(() => (account.value ? __('Leave empty to keep what is stored.') : ''))

const TEXTS = {
  parcel: {
    title: __('Parcels', null, 'Swiss Post'),
    text: __('The franking licence for parcels, and the access Swiss Post gave you for its web service.'),
  },
  stamp: {
    title: __('WebStamp stamps'),
    text: __('The account you use on webstamp.post.ch, under Webservice WebStamp.'),
  },
  prices: {
    title: __('Price of the parcels'),
    text: __('What you pay with your contract, VAT included. An empty price is the public one.'),
  },
  size: { title: __('Label size'), text: __('The size the label window opens with.') },
}

const FIELDS = {
  parcel: [
    { key: 'licence', label: __('Franking licence') },
    { key: 'client_identifier', label: __('Client identifier') },
    { key: 'client_secret', label: __('Client secret'), type: 'password' },
  ],
  stamp: [
    { key: 'user', label: __('Customer number') },
    { key: 'password', label: __('Password of the web service'), type: 'password' },
  ],
}
const INTERFACES = [
  { label: __('Digital Commerce API (access given since June 2023)'), value: 'DCAPI' },
  { label: __('Barcode web service (older access)'), value: 'WEDEC' },
]

const ownPrices = () =>
  Object.fromEntries(
    card.value.prices.map((service) => [
      service.code,
      Object.fromEntries(service.tiers.map((tier) => [tier.up_to, tier.price === tier.public ? '' : String(tier.price)])),
    ]),
  )
const form = reactive({
  ...Object.fromEntries((FIELDS[props.part] ?? []).map((field) => [field.key, ''])),
  ...(props.part === 'parcel' ? { interface: card.value.parcel?.interface ?? 'DCAPI' } : {}),
  ...(props.part === 'prices' ? { prices: ownPrices() } : {}),
  ...(props.part === 'size' ? { size: card.value.label_size } : {}),
})
const stored = JSON.stringify(form)
const isDirty = computed(() => JSON.stringify(form) !== stored)
const failure = ref('')

const REQUESTS = {
  prices: () => ['save_prices', { prices: JSON.stringify(form.prices) }],
  size: () => ['save_label_size', { size: form.size }],
}

async function save() {
  failure.value = ''
  const [method, params] = REQUESTS[props.part]?.() ?? ['save_account', { kind: props.part, values: JSON.stringify(form) }]
  const { data, error } = await change(method, params)
  if (!data) {
    failure.value = errorMessage(error)
    return
  }
  toast.success(account.value ? __('Swiss Post accepts this account.') : __('Saved'))
  emit('back')
}
</script>

<template>
  <SettingsConfigHeader :title="`La Poste · ${TEXTS[part].title}`" :description="TEXTS[part].text" :dirty="isDirty" @back="emit('back')">
    <template #actions>
      <Button
        type="submit"
        :form="formId"
        variant="solid"
        theme="gray"
        :loading="loading"
        :label="FIELDS[part] ? __('Save and check') : __('Save')"
      />
    </template>
  </SettingsConfigHeader>

  <SettingsBody v-scroll-fade>
    <form :id="formId" class="space-y-4" autocomplete="off" @submit.prevent="save">
      <p v-if="failure" class="neo-error" role="alert">{{ failure }}</p>

      <template v-if="FIELDS[part]">
        <FormControl
          v-for="field in FIELDS[part]"
          :key="field.key"
          v-model="form[field.key]"
          :type="field.type ?? 'text'"
          :label="field.label"
          :required="!account"
          :placeholder="account && !field.type ? account.number && ['licence', 'user'].includes(field.key) ? account.number : '' : ''"
          :description="kept"
          autocomplete="off"
        />
        <FormControl v-if="part === 'parcel'" v-model="form.interface" type="select" :label="__('Access')" :options="INTERFACES" />
        <p v-if="part === 'parcel'" class="neo-note">
          <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>{{
            __('The first labels carry the word SPECIMEN until Swiss Post has checked them: such a label cannot be posted.')
          }}</span>
        </p>
        <p v-else-if="account && !account.for_real" class="neo-note">
          <span class="lucide-info mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>{{ __('This is a test account: its stamps cannot be posted.') }}</span>
        </p>
      </template>

      <template v-else-if="part === 'prices'">
        <fieldset v-for="service in card.prices" :key="service.code" class="m-0 border-0 p-0">
          <legend class="neo-part">{{ service.title }}</legend>
          <div class="grid gap-3 sm:grid-cols-3">
            <FormControl
              v-for="tier in service.tiers"
              :key="tier.up_to"
              v-model="form.prices[service.code][tier.up_to]"
              type="number"
              step="0.05"
              min="0"
              :label="__('Up to {0} kg', [tier.up_to])"
              :placeholder="bareMoney(tier.public)"
            >
              <template #prefix><span class="text-sm text-ink-gray-5">{{ card.currency }}</span></template>
            </FormControl>
          </div>
        </fieldset>
      </template>

      <FormControl
        v-else
        v-model="form.size"
        type="select"
        :label="__('Label size')"
        :options="card.label_sizes.map((value) => ({ label: value, value }))"
      />
    </form>
  </SettingsBody>
</template>
