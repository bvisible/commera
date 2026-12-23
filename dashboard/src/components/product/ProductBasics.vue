<script setup>
import { computed } from 'vue' // //// Neoffice
import { FormControl } from 'frappe-ui'
import RichTextField from '../RichTextField.vue'
import ProductSection from './ProductSection.vue'

// //// Neoffice — `props` is read by the length of the short text below
const props = defineProps({
  draft: { type: Object, required: true },
  titleError: { type: String, default: '' },
})

//// Neoffice — a guide, not a limit: a longer text is saved, and says it is long.
const SHORT_TEXT = 160
const shortLength = computed(() => (props.draft.short_description ?? '').length)
</script>

<template>
  <ProductSection id="product-details" :title="__('Details')">
    <div class="space-y-4">
      <FormControl v-model="draft.title" :label="__('Title')" :error="titleError" required />
      <!-- //// Neoffice — the line under the title (design board 21); upstream has no such field. -->
      <div>
        <div class="mb-1.5 flex items-baseline justify-between gap-3">
          <label class="text-sm text-ink-gray-6" for="product-short-description">{{ __('Short text') }}</label>
          <span class="text-sm tabular-nums" :class="shortLength > SHORT_TEXT ? 'text-ink-amber-7' : 'text-ink-gray-6'">
            {{ __('{0} of {1}', [shortLength, SHORT_TEXT]) }}
          </span>
        </div>
        <!-- //// Neoffice — a long text is kept, and says what it does to the page. -->
        <FormControl
          id="product-short-description"
          v-model="draft.short_description"
          :rows="2"
          type="textarea"
          :description="shortLength > SHORT_TEXT ? __('Long: on a phone, it pushes the button to buy down. It is saved as it is.') : __('Under the title, beside the button to buy.')"
        />
      </div>
      <!-- //// -->
      <RichTextField
        v-model="draft.description"
        :label="__('Description')"
        :description="__('Shown on the product page.')"
        min-height="min-h-32"
      />
    </div>
  </ProductSection>
</template>
