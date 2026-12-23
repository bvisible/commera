<!-- //// Neoffice — added file (no upstream equivalent).
     The card as the server draws it (commera_loyalty/card_art.py): the same drawing in the shop, the email and the sheet. -->
<script setup>
defineProps({
  // An SVG of ours; every word in it is escaped where it is written.
  drawing: { type: String, default: '' },
})
</script>

<template>
  <div class="neo-giftcard" v-html="drawing" />
</template>
