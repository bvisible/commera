<!-- //// Neoffice — added file (no upstream equivalent) -->
<!-- A product as a search engine shows it (design board 35). -->
<script setup>
import { fullMoney } from '../../data/format'
import { __ } from '../../data/translation'
</script>

<template>
  <div
    class="relative w-60 rounded-4 bg-surface-base p-3 shadow-lg ring-1 ring-outline-gray-1 transition-transform duration-300 ease-out-strong motion-reduce:transition-none group-hover:-translate-y-1"
  >
    <div class="flex items-center gap-2 rounded-full px-2.5 py-1 text-xs text-ink-gray-6 ring-1 ring-outline-gray-2">
      <span class="lucide-search size-3" />{{ __('glass carafe', null, 'Typed in a search engine') }}
    </div>
    <div class="mt-2.5 flex items-center gap-2.5">
      <div class="min-w-0 flex-1">
        <p class="truncate text-sm font-semibold text-ink-blue-7">{{ __('Glass carafe', null, 'A product found') }}</p>
        <span class="mt-1.5 block h-1 rounded-full bg-surface-gray-3" />
        <p class="mt-1.5 truncate text-xs text-ink-green-7">{{ fullMoney(24) }} · {{ __('In stock') }}</p>
      </div>
      <span class="grid size-10 shrink-0 place-content-center rounded-3 bg-surface-blue-2 text-ink-gray-5"><span class="lucide-milk size-5" /></span>
    </div>
  </div>
</template>
