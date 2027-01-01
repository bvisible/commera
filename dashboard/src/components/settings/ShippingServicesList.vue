<script setup>
import { Badge, Button, Switch } from 'frappe-ui'
import IntegrationLogo from '../integrations/IntegrationLogo.vue'
import DeliveryOptionRow from './DeliveryOptionRow.vue'
import { __ } from '../../data/translation'

defineProps({
  groups: { type: Array, required: true },
  rowCounts: { type: Object, default: () => ({}) },
  busy: { type: Boolean, default: false },
  readOnly: { type: Boolean, default: false }, //// Neoffice
})

defineEmits([
  'add-service',
  'edit',
  'delete',
  'toggle',
  'add-to-rule',
  'configure',
  'connect',
  'toggle-carrier',
])
</script>

<template>
  <div class="flex flex-col gap-3">
    <section
      v-for="group in groups"
      :key="group.key"
      class="rounded-6 border border-outline-gray-2"
      :aria-label="group.label"
    >
      <div class="flex items-center gap-3 px-3 py-2.5">
        <div class="flex min-w-0 flex-1 items-center gap-3" :class="{ 'opacity-60': group.dimmed }">
          <IntegrationLogo
            :slug="group.key === 'offline' ? 'commera' : (group.card?.slug ?? group.key)"
            :label="group.label"
            :logo="group.card?.logo ?? ''"
            size="sm"
          />

          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <p class="truncate text-base font-medium text-ink-gray-8">{{ group.label }}</p>
              <Badge v-if="group.badge" :label="group.badge.label" :theme="group.badge.theme" variant="subtle" />
            </div>
            <p v-if="group.subtitle" class="mt-0.5 truncate text-sm text-ink-gray-5">{{ group.subtitle }}</p>
          </div>
        </div>

        <!-- //// Neoffice — a carrier is connected and configured by the system manager only: its card says so -->
        <div v-if="group.card && !readOnly && !group.card.read_only" class="ms-auto flex shrink-0 items-center gap-2">
          <template v-if="group.connected">
            <Button :label="__('Configure')" @click="$emit('configure', group.card.slug)" />
            <Switch
              :model-value="true"
              size="sm"
              :disabled="busy"
              :aria-label="__('Turn off {0}', [group.label])"
              @update:model-value="$emit('toggle-carrier', group.card, $event)"
            />
          </template>
          <Button
            v-else-if="group.card.available"
            :label="__('Connect')"
            :disabled="busy"
            @click="$emit('connect', group.card)"
          />
        </div>
      </div>

      <!-- //// Neoffice — nothing is added by who only reads -->
      <div v-if="group.services.length || (group.canAdd && !readOnly)" class="border-t border-outline-gray-1 px-3">
        <div class="divide-y divide-outline-gray-1">
          <DeliveryOptionRow
            v-for="option in group.services"
            :key="option.name"
            :option="option"
            :row-count="rowCounts[option.name] ?? 0"
            :busy="busy"
            :read-only="readOnly"
            @edit="$emit('edit', $event)"
            @delete="$emit('delete', $event)"
            @toggle="$emit('toggle', option, $event)"
            @add-to-rule="$emit('add-to-rule', $event)"
          />
        </div>
        <!-- //// Neoffice — nothing is added by who only reads -->
        <div v-if="group.canAdd && !readOnly" class="py-2" :class="{ 'border-t border-outline-gray-1': group.services.length }">
          <Button
            :label="__('Add {0} service', [group.label])"
            icon-left="lucide-plus"
            variant="ghost"
            @click="$emit('add-service', group.provider)"
          />
        </div>
      </div>
    </section>
  </div>
</template>
