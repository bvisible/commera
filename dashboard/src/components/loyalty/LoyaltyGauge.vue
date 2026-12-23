<!-- //// Neoffice — added file (no upstream equivalent).
     The gauge a buyer sees, drawn from the server's own answer (commera_loyalty/levels.py): nothing is counted here. -->
<script setup>
import { computed } from 'vue'
import LoyaltyMedal from './LoyaltyMedal.vue'
import NeoMeter from '../neo/NeoMeter.vue'
import { __ } from '../../data/translation'

const props = defineProps({ standing: { type: Object, required: true } })

const MARK = '\u0000'
// One string for the translator; the amount that is left is written in bold.
const sentence = computed(() => {
  const { left, next, next_earns: earns } = props.standing
  return __('{0} more to reach the {1} level, where {2} earns {3}.', [MARK, next, earns?.spent, earns?.points])
    .split(MARK)
    .flatMap((part, index) => (index ? [{ bold: true, text: left }, { text: part }] : [{ text: part }]))
})
</script>

<template>
  <div>
    <div class="neo-gauge" aria-hidden="true">
      <NeoMeter class="neo-gauge__bar" :share="standing.share" />
      <span v-for="level in standing.levels" :key="level.name" class="neo-gauge__stop">
        <LoyaltyMedal :color="level.color" :reached="level.reached" />
      </span>
    </div>
    <ol class="neo-gauge__names" :class="{ 'neo-gauge__names--long': standing.levels.length > 3 }">
      <li v-for="level in standing.levels" :key="level.name">
        <bdi :class="{ 'neo-gauge__name--reached': level.reached }">{{ level.name }}</bdi>
        <span>{{ level.starts_at }}</span>
      </li>
    </ol>
    <p v-if="standing.next" class="neo-gauge__left">
      <component :is="part.bold ? 'strong' : 'span'" v-for="(part, index) in sentence" :key="index">{{ part.text }}</component>
    </p>
  </div>
</template>
