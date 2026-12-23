<!-- //// Neoffice — added file (no upstream equivalent).
     What Swiss Post asks for before it is linked, in the card at the side of the window (design board e4). -->
<script setup>
import { language } from '../../data/boot'
import { useSwissPost } from '../../data/swissPost'

const { card } = useSwissPost()

// post.ch, « Labels for domestic parcels, business customers »: how to ask for the licence.
const LICENCE_PAGES = {
  de: 'de/pakete-versenden/frankieren/paketetiketten-inland/geschaeftskunden',
  en: 'en/sending-parcels/franking/domestic-parcel-labels/business-customers',
  fr: 'fr/expedier-des-colis/affranchissement/etiquettes-colis-suisse/clientele-commerciale',
  it: 'it/spedire-pacchi/affrancare/etichette-pacchi-svizzera/clientela-commerciale',
}
const licencePage = `https://www.post.ch/${LICENCE_PAGES[language.slice(0, 2)] ?? LICENCE_PAGES.en}`
</script>

<template>
  <div v-if="card">
    <p class="neo-eyebrow m-0">{{ __('Link Swiss Post') }}</p>
    <dl class="m-0 mt-8">
      <div class="border-t border-outline-gray-2 py-3">
        <dt class="text-base font-medium text-ink-gray-8">{{ __('For parcels') }}</dt>
        <dd class="neo-help m-0 mt-1">
          {{ __('A franking licence for parcels and an access to its web service. Swiss Post gives them to its customers with an invoice.') }}
        </dd>
        <dd class="neo-help m-0 mt-2">
          {{ __('The first labels carry the word SPECIMEN until Swiss Post has checked them: such a label cannot be posted.') }}
        </dd>
      </div>
      <div class="border-t border-outline-gray-2 py-3">
        <dt class="text-base font-medium text-ink-gray-8">{{ __('For small items') }}</dt>
        <dd class="neo-help m-0 mt-1">{{ __('A WebStamp account is enough: a stamp is ordered one at a time, without a licence.') }}</dd>
      </div>
    </dl>
    <p class="m-0 border-t border-outline-gray-2 pt-3">
      <a class="neo-textlink" :href="licencePage" target="_blank" rel="noopener">
        {{ __('Ask Swiss Post for a licence') }} →
      </a>
    </p>
  </div>
</template>
