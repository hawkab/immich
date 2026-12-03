<script lang="ts">
  import Thumbnail from '#lib/components/assets/thumbnail/Thumbnail.svelte';
  import EncryptionEstimate from '#lib/components/media-encryption/EncryptionEstimate.svelte';
  import Timeline from '#lib/components/timeline/Timeline.svelte';
  import { AssetMultiSelectManager } from '#lib/managers/asset-multi-select-manager.svelte.ts';
  import { authManager } from '#lib/managers/auth-manager.svelte.ts';
  import type { TimelineAsset, TimelineManagerOptions } from '#lib/managers/timeline-manager/types.ts';
  import { queryClient } from '#lib/queries/client.ts';
  import { getAssetEncryptionPreview, saveAssetEncryption } from '#lib/queries/media-encryption.query.ts';
  import { getIncomingPartnersQuery } from '#lib/queries/partner.query.ts';
  import { mediaQueryManager } from '#lib/stores/media-query-manager.svelte.ts';
  import { AssetVisibility } from '@immich/sdk';
  import { Alert, Button, Modal, ModalBody, ModalFooter } from '@immich/ui';
  import { createQuery } from '@tanstack/svelte-query';
  import { t } from 'svelte-i18n';

  let { onClose, excludedIds }: { onClose: () => void; excludedIds: string[] } = $props();
  const selection = new AssetMultiSelectManager();
  const userId = $derived(authManager.authenticated ? authManager.user.id : undefined);
  const partners = createQuery(() => getIncomingPartnersQuery(userId));
  const editablePartners = $derived((partners.data ?? []).filter(({ canEdit }) => canEdit));
  const editableOwners = $derived(new Set([userId, ...editablePartners.map(({ id }) => id)]));

  let owner = $state('');
  let review = $state(false);
  let busy = $state(false);
  let writeError = $state('');
  const options = $derived<TimelineManagerOptions>({
    visibility: AssetVisibility.Timeline,
    userId: owner || undefined,
    withPartners: !owner && editablePartners.length > 0,
  });
  const excluded = $derived(new Set(excludedIds));

  function selectionStatus(asset: TimelineAsset) {
    if (excluded.has(asset.id)) return $t('admin.media_encryption_gallery_excluded');
    if (!editableOwners.has(asset.ownerId)) {
      return $t('admin.media_encryption_gallery_unavailable');
    }
  }

  const selectedAssets = $derived(
    selection.assets.filter(({ id, ownerId }) => !excluded.has(id) && editableOwners.has(ownerId)),
  );
  const ids = $derived(selectedAssets.map(({ id }) => id).sort());
  const preview = createQuery(() => ({
    ...getAssetEncryptionPreview(ids, 'plaintext'),
    enabled: review && ids.length > 0,
  }));
  const ready = $derived(!!preview.data && !preview.isError && !preview.isFetching);

  function close() {
    if (!busy) onClose();
  }

  async function apply() {
    if (busy || !ids.length) return;
    const selection = ids;
    busy = true;
    writeError = '';
    try {
      await queryClient.fetchQuery(getAssetEncryptionPreview(selection, 'plaintext'));
      await saveAssetEncryption(selection, 'plaintext', true);
      onClose();
    } catch (issue) {
      writeError = (issue as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Modal
  title={$t('admin.media_encryption_gallery_title')}
  icon={false}
  size={mediaQueryManager.maxMd ? 'full' : 'giant'}
  class="max-h-dvh min-h-0"
  closeOnEsc={!busy}
  onClose={close}
>
  <ModalBody class="flex min-h-0 flex-col px-0 sm:h-[min(70dvh,46rem)]">
    <div class="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
      <div class="flex flex-wrap gap-1" role="group" aria-label={$t('photos_and_videos')}>
        <Button color={review ? 'secondary' : 'primary'} aria-pressed={!review} onclick={() => (review = false)}>
          {$t('admin.media_encryption_gallery_all')}
        </Button>
        <Button color={review ? 'primary' : 'secondary'} aria-pressed={review} onclick={() => (review = true)}>
          {$t('selected')}{ids.length ? ` · ${ids.length}` : ''}
        </Button>
      </div>
      {#if editablePartners.length && !review}
        <select
          aria-label={$t('admin.media_encryption_gallery_owner')}
          class="max-w-full rounded-lg border border-immich-fg/20 px-2 py-2 dark:border-immich-dark-fg/30"
          disabled={busy}
          bind:value={owner}
        >
          <option value="">{$t('admin.media_encryption_gallery_all_owners')}</option>
          <option value={userId}>{$t('admin.media_encryption_gallery_my_media')}</option>
          {#each editablePartners as partner (partner.id)}
            <option value={partner.id}>{partner.name}</option>
          {/each}
        </select>
      {/if}
    </div>

    <div class="relative min-h-0 grow">
      <div class="absolute inset-0 px-3" class:invisible={review} inert={busy || review}>
        <Timeline enableRouting={false} isSelectionMode assetInteraction={selection} {options} {selectionStatus}>
          {#snippet empty()}
            <p class="p-3 text-sm">{$t('admin.media_encryption_gallery_empty')}</p>
          {/snippet}
        </Timeline>
      </div>
      {#if review}
        <div class="absolute inset-0 overflow-y-auto p-4" inert={busy}>
          <div class="flex flex-wrap gap-2">
            {#each selectedAssets as asset (asset.id)}
              <Thumbnail
                {asset}
                thumbnailSize={112}
                showSelection
                selected
                disabled={busy}
                disableLinkMouseOver
                onSelect={() => {
                  if (!busy) selection.removeAssetFromMultiselectGroup(asset.id);
                }}
              />
            {:else}
              <p class="text-sm">{$t('admin.media_encryption_gallery_no_selection')}</p>
            {/each}
          </div>
        </div>
      {/if}
    </div>
  </ModalBody>
  <ModalFooter class="flex-col items-stretch gap-2 px-4 py-3 pb-[max(.75rem,env(safe-area-inset-bottom))]">
    {#if writeError}
      <Alert color="danger" title={writeError} />
    {:else if preview.isError}
      <Alert color="warning" title={preview.error.message} />
      <Button color="secondary" onclick={() => preview.refetch()}>{$t('admin.media_encryption_refresh')}</Button>
    {/if}
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div aria-live="polite">
        <p class="font-medium">{$t('selected_count', { values: { count: ids.length } })}</p>
        {#if ids.length}
          <p class="text-sm">{$t('admin.media_encryption_gallery_effect')}</p>
        {/if}
      </div>
      <div class="flex flex-wrap gap-2">
        <Button color="secondary" disabled={busy} onclick={close}>{$t('cancel')}</Button>
        <Button disabled={!ids.length || busy || (review && !ready)} onclick={apply}>
          {$t('admin.media_encryption_exception_add')}{ids.length ? ` · ${ids.length}` : ''}
        </Button>
      </div>
    </div>
    {#if review && ready && preview.data?.decryptFiles}
      <EncryptionEstimate estimate={preview.data} />
    {/if}
  </ModalFooter>
</Modal>
