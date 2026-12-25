<!-- //// Neoffice — added file (no upstream equivalent).
     One cart nobody ordered: every article, who left it, and their reminder. `cart` is its key; empty, the window is closed. -->
<script setup>
import { computed, watch } from 'vue'
import { Button, Skeleton, toast } from 'frappe-ui'
import NeoDrawer from './NeoDrawer.vue'
import { reminderText, whyNoReminder } from './cartText'
import { abandonedCheckoutActions } from '../../data/abandonedCheckouts'
import { useAdminRead } from '../../data/api'
import { errorMessage } from '../../data/errors'
import { count, fullMoney, longDate } from '../../data/format'
import { __ } from '../../data/translation'
import { customerRoute } from '../../ia/routes'

const emit = defineEmits(['reminded'])
const { call, loading: isSending } = abandonedCheckoutActions
const key = defineModel('cart', { type: String, default: '' })
const open = computed({ get: () => Boolean(key.value), set: (value) => value || (key.value = '') })

const read = useAdminRead('neo_carts.get_cart', { params: () => ({ cart: key.value }), immediate: false, quiet: true })
watch(key, (value) => value && read.reload(), { immediate: true })
// The answer of the cart opened before is not this one's.
const detail = computed(() => (read.data?.key === key.value ? read.data : null))

// Not « Visitor » before the answer, nor for a cart that is gone.
const title = computed(() => (detail.value ? detail.value.buyer || detail.value.email || __('Visitor') : __('This cart')))

const about = computed(() =>
  [
    [__('Email'), detail.value.email],
    [__('Shop'), detail.value.shop],
    [__('Last activity'), longDate(detail.value.last_activity_on)],
    [__('Reminder', null, 'The reminder of a cart'), reminderText(detail.value.reminder)],
  ].filter(([, value]) => value),
)

async function remind() {
  const { checkout } = detail.value.reminder
  if (!(await call('send_recovery_email_now', { checkout_name: checkout }))) return
  toast.success(__('E-mail on its way to {0}', [detail.value.email]))
  read.reload()
  emit('reminded')
}
</script>

<template>
  <NeoDrawer v-model:open="open" small :eyebrow="__('Cart', null, 'The cart of a shopper')" :title="title">
    <p v-if="read.error && !detail" class="neo-note flex-wrap">
      <span class="min-w-0 basis-full">{{ errorMessage(read.error) }}</span>
      <Button :label="__('Try again')" variant="ghost" @click="read.reload()" />
    </p>
    <div v-else-if="!detail" class="flex flex-col gap-3" aria-hidden="true">
      <Skeleton v-for="row in 3" :key="row" class="h-12 w-full rounded-lg" />
    </div>
    <template v-else>
      <p class="neo-eyebrow neo-section !mt-0">{{ __('In the cart') }}</p>
      <ul class="m-0 list-none p-0">
        <li v-for="(article, index) in detail.articles" :key="index" class="neo-row justify-between">
          <span class="neo-line__name min-w-0 break-words">{{ article.title }}</span>
          <span class="neo-line__meta shrink-0 tabular-nums">{{ count(article.qty) }} ×</span>
        </li>
      </ul>
      <p class="neo-row m-0 justify-between">
        <span class="neo-line__meta">{{ __('Amount of the articles, without delivery') }}</span>
        <strong class="tabular-nums">{{ fullMoney(detail.amount) }}</strong>
      </p>
    </template>

    <template #rail>
      <p class="neo-eyebrow mb-3">{{ __('This cart') }}</p>
      <template v-if="detail">
        <dl class="m-0">
          <div v-for="[label, value] in about" :key="label" class="neo-row items-start justify-between">
            <dt class="shrink-0 whitespace-nowrap text-ink-gray-6">{{ label }}</dt>
            <dd class="m-0 min-w-0 text-end text-base-medium text-ink-gray-9 [overflow-wrap:anywhere]">{{ value }}</dd>
          </div>
        </dl>
        <RouterLink v-if="detail.customer" class="neo-textlink mt-3" :to="customerRoute(detail.customer)">{{ __('Open their page', null, 'The page of a customer') }} →</RouterLink>
        <div class="mt-auto flex flex-col gap-3 pt-4">
          <p v-if="!detail.reminder.can_send" class="neo-help m-0">{{ whyNoReminder(detail.reminder) }}</p>
          <Button
            v-else
            variant="solid"
            theme="gray"
            size="md"
            class="w-full"
            :label="__('Send the reminder', null, 'The reminder of a cart')"
            :loading="isSending"
            @click="remind"
          />
        </div>
      </template>
    </template>
  </NeoDrawer>
</template>
