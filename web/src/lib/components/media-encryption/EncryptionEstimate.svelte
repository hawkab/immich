<script lang="ts">
  import type { EncryptionEstimate } from '#lib/queries/media-encryption.query.ts';
  import { getByteUnitString } from '#lib/utils/byte-units.ts';
  import { locale, t } from 'svelte-i18n';

  let { estimate }: { estimate: EncryptionEstimate } = $props();
  const format = $derived(new Intl.NumberFormat($locale ?? undefined));
  const bytes = (value: number) => getByteUnitString(value, $locale ?? undefined);
</script>

<div class="space-y-2 rounded-lg bg-primary/5 p-3 text-sm">
  <p class="font-medium">{$t('admin.media_encryption_impact')}</p>
  <div class="space-y-0.5">
    {#if estimate.encryptFiles > 0}
      <p>{$t('admin.media_encryption_will_encrypt', { values: { count: format.format(estimate.encryptFiles) } })}</p>
    {/if}
    {#if estimate.decryptFiles > 0}
      <p>{$t('admin.media_encryption_will_decrypt', { values: { count: format.format(estimate.decryptFiles) } })}</p>
    {/if}
    {#if !estimate.encryptFiles && !estimate.decryptFiles}
      <p>{$t('admin.media_encryption_no_conversion')}</p>
    {/if}
  </div>
  {#if estimate.stagingBytes || estimate.estimatedDeltaBytes}
    <details>
      <summary class="w-fit cursor-pointer text-primary">{$t('admin.media_encryption_space_details')}</summary>
      <dl class="mt-2 grid grid-cols-[minmax(0,1fr)_auto] gap-1 tabular-nums">
        <dt>{$t('admin.media_encryption_delta')}</dt>
        <dd>
          {estimate.estimatedDeltaBytes > 0 ? '+' : estimate.estimatedDeltaBytes < 0 ? '−' : ''}{bytes(
            Math.abs(estimate.estimatedDeltaBytes),
          )}
        </dd>
        <dt>{$t('admin.media_encryption_staging')}</dt>
        <dd>{bytes(estimate.stagingBytes)}</dd>
      </dl>
    </details>
  {/if}
</div>
