<script lang="ts">
  import EncryptionEstimate from '#lib/components/media-encryption/EncryptionEstimate.svelte';
  import {
    getAssetEncryptionPreview,
    getEncryptionExceptions,
    saveAssetEncryption,
    type EncryptionMode,
  } from '#lib/queries/media-encryption.query.ts';
  import { Route } from '#lib/route.ts';
  import { getAssetMediaUrl } from '#lib/utils.ts';
  import { readEncryptionIds } from '#lib/utils/media-encryption.ts';
  import { AssetMediaSize } from '@immich/sdk';
  import { Alert, Button } from '@immich/ui';
  import { createQuery } from '@tanstack/svelte-query';
  import { tick } from 'svelte';
  import { t } from 'svelte-i18n';

  let open = $state(false);
  let links = $state('');
  let busy = $state(false);
  let error = $state('');
  let gallery = $state<{
    component: typeof import('#lib/modals/MediaEncryptionPickerModal.svelte').default;
    excludedIds: string[];
  }>();
  const galleryButtonId = $props.id();
  const list = createQuery(() => ({ ...getEncryptionExceptions(), enabled: open }));
  const selection = $derived(readEncryptionIds(links));
  const entries = $derived(list.data?.toSorted((a, b) => a.name.localeCompare(b.name)));
  const ids = $derived(selection.ids.filter((id) => !entries?.some((entry) => entry.id === id)));
  const preview = createQuery(() => ({
    ...getAssetEncryptionPreview(ids, 'plaintext'),
    enabled: open && !!entries && !selection.invalid && ids.length > 0,
  }));
  const ready = $derived(!!preview.data && !preview.isError && !preview.isFetching && !selection.invalid);

  async function openGallery() {
    if (!entries || busy) return;
    const excludedIds = entries.map(({ id }) => id);
    busy = true;
    error = '';
    try {
      const { default: component } = await import('#lib/modals/MediaEncryptionPickerModal.svelte');
      gallery = { component, excludedIds };
    } catch (issue) {
      error = (issue as Error).message;
    } finally {
      busy = false;
    }
  }

  async function closeGallery() {
    gallery = undefined;
    await tick();
    document.getElementById(galleryButtonId)?.focus();
  }

  async function save(selected: string[], mode: EncryptionMode) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      await saveAssetEncryption(selected, mode, true);
      if (mode === 'plaintext') links = '';
    } catch (issue) {
      error = (issue as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<details bind:open class="rounded-xl border border-immich-fg/15 p-4 dark:border-immich-dark-fg/20">
  <summary class="cursor-pointer font-semibold">{$t('admin.media_encryption_exceptions')}</summary>
  {#if open}
    <div class="mt-3 space-y-3">
      <p class="text-sm">{$t('admin.media_encryption_exceptions_hint')}</p>
      {#if error}<Alert color="danger" title={error} />{/if}
      {#if list.isError}
        <Alert color="warning" title={$t('admin.media_encryption_status_error')} />
        <Button color="secondary" disabled={list.isFetching} onclick={() => list.refetch()}>
          {$t('admin.media_encryption_refresh')}
        </Button>
      {:else if entries}
        <Button id={galleryButtonId} disabled={busy} onclick={openGallery}
          >{$t('admin.media_encryption_gallery_open')}</Button
        >
        {#if entries.length}
          <ul class="max-h-64 divide-y divide-immich-fg/10 overflow-y-auto dark:divide-immich-dark-fg/10">
            {#each entries as entry (entry.id)}
              <li class="flex flex-wrap items-center justify-between gap-2 py-2">
                <a
                  href={Route.viewAsset({ id: entry.id })}
                  target="_blank"
                  rel="noopener"
                  class="flex min-w-0 items-center gap-2 text-sm wrap-break-word text-primary"
                >
                  <img
                    class="size-10 shrink-0 rounded object-cover"
                    src={getAssetMediaUrl({ id: entry.id, size: AssetMediaSize.Thumbnail })}
                    alt=""
                    loading="lazy"
                  />
                  <span class="min-w-0">
                    <span class="block underline underline-offset-2">{entry.name}</span>
                    {#if entry.phase}
                      <span class="block text-xs text-immich-fg/75 dark:text-immich-dark-fg/75"
                        >{$t(`admin.media_encryption_exception_phase_${entry.phase}`)}</span
                      >
                    {/if}
                  </span>
                </a>
                <Button
                  color="secondary"
                  disabled={busy}
                  onclick={() => save([entry.id], 'inherit')}
                  aria-label={$t('admin.media_encryption_exception_restore_named', { values: { name: entry.name } })}
                >
                  {$t('admin.media_encryption_exception_restore')}
                </Button>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="text-sm">{$t('admin.media_encryption_exceptions_empty')}</p>
        {/if}
        <details class="space-y-2 border-t border-immich-fg/15 pt-3 dark:border-immich-dark-fg/20">
          <summary class="cursor-pointer text-sm text-primary">{$t('admin.media_encryption_by_link')}</summary>
          <label class="flex flex-col gap-1 text-sm">
            {$t('admin.media_encryption_exception_links')}
            <textarea
              bind:value={links}
              disabled={busy}
              rows="2"
              class="rounded-lg border border-immich-fg/20 p-2 dark:border-immich-dark-fg/30"></textarea>
          </label>
          {#if selection.invalid}
            <p role="status" class="text-sm">{$t('admin.media_encryption_invalid_link')}</p>
          {:else if selection.ids.length && !ids.length}
            <p role="status" class="text-sm">{$t('admin.media_encryption_exceptions_already_added')}</p>
          {:else if preview.isError}
            <Alert color="warning" title={preview.error.message} />
          {:else if ids.length && preview.isFetching}
            <p role="status" class="text-sm">{$t('admin.media_encryption_calculating')}</p>
          {:else if ready && preview.data?.decryptFiles}
            <EncryptionEstimate estimate={preview.data} />
          {/if}
          <Button disabled={busy || !ids.length || !ready} onclick={() => save(ids, 'plaintext')}>
            {$t('admin.media_encryption_exception_add')}
          </Button>
        </details>
      {:else}
        <p role="status">{$t('loading')}</p>
      {/if}
    </div>
  {/if}
</details>

{#if gallery}
  <gallery.component excludedIds={gallery.excludedIds} onClose={closeGallery} />
{/if}
