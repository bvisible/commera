<!-- //// Neoffice — added file (no upstream equivalent): Nora's icon is her orb from the design system, moving, or still when motion is
//// reduced. The sphere fills 78 % of its image, so it is drawn at 24 px in the 16 px slot of a sidebar row. -->
<template>
  <span class="inline-flex size-4 shrink-0 items-center justify-center" aria-hidden="true">
    <picture class="dark:hidden">
      <source media="(prefers-reduced-motion: reduce)" srcset="/assets/nora/images/nora-orb.svg" />
      <img src="/assets/nora/images/nora-orb-28.webp" alt="" class="size-6 max-w-none" />
    </picture>
    <picture class="hidden dark:block">
      <source media="(prefers-reduced-motion: reduce)" srcset="/assets/nora/images/nora-orb-dark.svg" />
      <img src="/assets/nora/images/nora-orb-28-dark.webp" alt="" class="size-6 max-w-none" />
    </picture>
  </span>
</template>
