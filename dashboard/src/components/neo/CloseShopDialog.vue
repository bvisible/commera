<!-- //// Neoffice — added file (no upstream equivalent).
     « Close the shop? » (design board 10, b3): which shop, what the visitors read, when it opens again. The same window
     changes the words of a shop already closed. -->
<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { DateTimePicker, Dialog, TabButtons, Textarea, dayjs } from 'frappe-ui'
import { bootValue, language } from '../../data/boot'
import { errorMessage } from '../../data/errors'
import { count } from '../../data/format'
import { DAY_FORMAT } from '../../data/neoGiftCards'
import { callClosure } from '../../data/shops'
import { __ } from '../../data/translation'
import { timeZoneName } from '../../utils/timeZoneName'

// The field stops there: the count is said when the end is near.
const MESSAGE_MAX = 500
// No comma before the hour: the picker would refuse a day typed alone, the way it shows it.
const MOMENT_FORMAT = `${DAY_FORMAT} HH:mm`

const props = defineProps({
  // get_closure: the shop, what closes it, the shops there are.
  closure: { type: Object, required: true },
})
const emit = defineEmits(['change'])
const open = defineModel('open', { type: Boolean, required: true })

const typed = reactive({ which: 'one', message: '', reopening: 'self', ends: '' })
const refusal = ref('')
const isSending = ref(false)
const opensNow = ref('')
const isChange = computed(() => Boolean(props.closure.closed))
// Both are written the same way, the largest unit first: they compare as text.
const isPast = computed(() => typed.reopening === 'date' && Boolean(typed.ends) && typed.ends <= opensNow.value)
const several = computed(() => props.closure.shops.length > 1)

// The hour is the shop's, wherever the merchant is.
const zone = bootValue('system_time_zone', '')
const zoneName = timeZoneName(zone, language)
const timeOfTheShop = () => (zone ? dayjs().tz(zone) : dayjs()).format('YYYY-MM-DD HH:mm:ss')

watch(
  open,
  (isOpen) => {
    if (!isOpen) return
    const { closed, last_message: lastMessage } = props.closure
    Object.assign(typed, {
      which: closed?.by === 'every_shop' ? 'all' : 'one',
      message: closed ? closed.message : lastMessage,
      reopening: closed?.ends ? 'date' : 'self',
      ends: closed?.ends ?? '',
    })
    refusal.value = ''
    opensNow.value = timeOfTheShop()
  },
  { immediate: true },
)

async function send() {
  isSending.value = true
  refusal.value = ''
  const { data, error } = await callClosure('close_shop', {
    shop: typed.which === 'all' ? null : props.closure.shop,
    message: typed.message,
    ends: typed.reopening === 'date' ? typed.ends : null,
  })
  isSending.value = false
  if (error) {
    refusal.value = errorMessage(error)
    return
  }
  open.value = false
  emit('change', data)
}
const actions = computed(() => [
  {
    label: isChange.value ? __('Save') : typed.which === 'all' && several.value ? __('Close the shops') : __('Close the shop'),
    variant: 'solid',
    loading: isSending.value,
    disabled: typed.reopening === 'date' && (!typed.ends || isPast.value),
    onClick: send,
  },
])
</script>

<template>
  <Dialog
    v-model:open="open"
    :title="isChange ? __('What the visitors read') : __('Close the shop?')"
    icon="lucide-lock"
    theme="amber"
    :actions="actions"
  >
    <div class="flex flex-col gap-5">
      <p class="m-0 text-p-base text-ink-gray-7">
        {{ __('The products and the cart close. The home page, the pages and the contact stay open, and so do the payments and the quotes under way.') }}
        {{ __('The reminders of the carts and the “back in stock” alerts wait until the shop opens again.') }}
      </p>
      <div v-if="several && !isChange" class="flex flex-col items-start gap-1.5">
        <span class="neo-line__name">{{ __('Which shop') }}</span>
        <TabButtons
          v-model="typed.which"
          class="max-w-full"
          :aria-label="__('Which shop')"
          :options="[
            { label: closure.title, value: 'one' },
            { label: __('The {0} shops', [count(closure.shops.length)]), value: 'all' },
          ]"
        />
      </div>
      <div class="flex flex-col gap-1.5">
        <p class="m-0 flex items-baseline justify-between gap-3">
          <label for="closing-message" class="neo-line__name">{{ __('What the visitors read') }}</label>
          <span v-if="typed.message.length > MESSAGE_MAX - 100" id="closing-message-count" class="neo-help">{{ typed.message.length }} / {{ MESSAGE_MAX }}</span>
        </p>
        <Textarea
          id="closing-message"
          v-model="typed.message"
          class="w-full"
          :rows="2"
          :maxlength="MESSAGE_MAX"
          :placeholder="__('Our shop is closed for the moment.')"
          aria-describedby="closing-message-count"
        />
      </div>
      <div class="flex flex-col items-start gap-1.5">
        <span class="neo-line__name">{{ __('Reopening', null, 'A shop closed for a while') }}</span>
        <TabButtons
          v-model="typed.reopening"
          class="max-w-full"
          :aria-label="__('Reopening', null, 'A shop closed for a while')"
          :options="[
            { label: __('I open it again myself'), value: 'self' },
            { label: __('On a date'), value: 'date' },
          ]"
        />
        <template v-if="typed.reopening === 'date'">
          <DateTimePicker
            v-model="typed.ends"
            class="neo-set__field"
            :format="MOMENT_FORMAT"
            :placeholder="__('Day and time')"
            :aria-label="__('Day and time')"
          />
          <!-- Said here: with a `min`, the picker empties a day typed too early without a word. -->
          <p v-if="isPast" class="neo-error m-0" role="alert">{{ __('Choose a time still to come.') }}</p>
          <p v-else class="neo-help m-0">
            {{ zoneName ? __('It opens again by itself at that time ({0}).', [zoneName]) : __('It opens again by itself at that time.') }}
          </p>
        </template>
      </div>
      <p v-if="refusal" class="neo-error m-0" role="alert">{{ refusal }}</p>
    </div>
  </Dialog>
</template>
