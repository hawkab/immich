<script lang="ts">
  import EncryptionChoices from '#lib/components/media-encryption/EncryptionChoices.svelte';
  import EncryptionEstimate from '#lib/components/media-encryption/EncryptionEstimate.svelte';
  import EncryptionFileList from '#lib/components/media-encryption/EncryptionFileList.svelte';
  import EncryptionProgress from '#lib/components/media-encryption/EncryptionProgress.svelte';
  import {
    getAssetEncryptionPreview,
    getAssetEncryptionStatus,
    saveAssetEncryption,
    type EncryptionMode,
  } from '#lib/queries/media-encryption.query.ts';
  import { Alert, Button, IconButton } from '@immich/ui';
  import { mdiLockOutline } from '@mdi/js';
  import { createQuery } from '@tanstack/svelte-query';
  import { Popover } from 'bits-ui';
  import { t } from 'svelte-i18n';

  let { assetIds }: { assetIds: string[] } = $props();
  let open = $state(false);
  let draft = $state<EncryptionMode>();
  let saving = $state(false);
  let error = $state('');

  const status = createQuery(() => ({ ...getAssetEncryptionStatus(assetIds), enabled: open }));
  const assetState = $derived(status.data);
  const showing = $derived<EncryptionMode | undefined>(draft ?? assetState?.mode ?? undefined);
  const changed = $derived(!!showing && !!assetState && showing !== assetState.mode);
  const preview = createQuery(() => ({
    ...getAssetEncryptionPreview(assetIds, showing),
    enabled: open && changed && !!assetState?.available,
  }));
  const buttons = $derived([
    { value: 'inherit' as const, label: $t('admin.media_encryption_asset_inherit') },
    { value: 'encrypted' as const, label: $t('admin.media_encryption_asset_encrypt') },
    { value: 'plaintext' as const, label: $t('admin.media_encryption_asset_decrypt') },
  ]);
  const converts = $derived(!!preview.data && (preview.data.encryptFiles > 0 || preview.data.decryptFiles > 0));
  const previewReady = $derived(!!preview.data && !preview.isFetching && !preview.isError);
  const shownProgress = $derived(
    assetState && {
      ...assetState,
      totalFiles: assetState.managedFiles,
      completedFiles: Math.max(0, (assetState.managedFiles ?? 0) - assetState.remainingFiles),
    },
  );

  function select(mode: EncryptionMode | undefined) {
    draft = mode;
    error = '';
  }

  async function save(immediate: boolean) {
    if (!showing || saving || status.isError || (changed && !previewReady)) return;
    saving = true;
    error = '';
    try {
      await saveAssetEncryption(assetIds, showing, immediate);
      draft = undefined;
    } catch (issue) {
      error = (issue as Error).message;
      await status.refetch();
    } finally {
      saving = false;
    }
  }
</script>

<Popover.Root
  bind:open
  onOpenChange={(value) => {
    if (!value) select(undefined);
  }}
>
  <Popover.Trigger>
    {#snippet child({ props })}
      <IconButton
        {...props}
        icon={mdiLockOutline}
        aria-label={$t('admin.media_encryption_asset_title')}
        title={$t('admin.media_encryption_asset_title')}
      />
    {/snippet}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      role="dialog"
      side="bottom"
      align="end"
      sideOffset={8}
      collisionPadding={12}
      aria-label={$t('admin.media_encryption_asset_title')}
      class="z-70 max-h-[calc(100dvh-6rem)] w-[min(26rem,calc(100vw-1.5rem))] space-y-4 overflow-y-auto rounded-xl border border-immich-fg/15 bg-immich-bg p-4 text-immich-fg shadow-xl dark:border-immich-dark-fg/20 dark:bg-immich-dark-bg dark:text-immich-dark-fg"
    >
      <div>
        <h2 class="font-semibold">{$t('admin.media_encryption_asset_title')}</h2>
        {#if assetIds.length > 1}
          <p class="text-sm text-immich-fg/70 dark:text-immich-dark-fg/70">
            {$t('selected_count', { values: { count: assetIds.length } })}
          </p>
        {/if}
      </div>
      {#if error}<Alert color="danger" title={error} />{/if}
      {#if status.isError}
        <Alert color="warning" title={$t('admin.media_encryption_status_error')} />
        <Button color="secondary" disabled={status.isFetching} onclick={() => status.refetch()}
          >{$t('admin.media_encryption_refresh')}</Button
        >
      {/if}
      {#if assetState && shownProgress}
        <div class="rounded-lg border border-immich-fg/15 p-3 dark:border-immich-dark-fg/20">
          <EncryptionProgress
            status={shownProgress}
            showCoverage={assetIds.length > 1}
            rule={assetState.mode === null ? $t('admin.media_encryption_asset_mixed') : undefined}
          />
          {#if assetState.files?.length}
            <EncryptionFileList files={assetState.files} assetId={assetIds[0]} />
          {/if}
        </div>
        {#if assetState.available}
          <EncryptionChoices
            legend={$t('admin.media_encryption_asset_policy')}
            options={buttons}
            bind:value={() => showing, select}
            disabled={saving || status.isError}
          />
          {#if changed && preview.isError}
            <Alert color="warning" title={preview.error.message} />
            <Button color="secondary" disabled={preview.isFetching} onclick={() => preview.refetch()}
              >{$t('admin.media_encryption_refresh')}</Button
            >
          {:else if changed && previewReady && preview.data}
            <EncryptionEstimate estimate={preview.data} />
          {:else if changed}
            <p class="text-sm" role="status">{$t('admin.media_encryption_calculating')}</p>
          {/if}
          {#if changed}
            <div class="flex flex-wrap gap-2">
              <Button disabled={saving || status.isError || !previewReady} onclick={() => save(true)}>
                {$t(
                  previewReady && !converts ? 'admin.media_encryption_save_rule' : 'admin.media_encryption_apply_now',
                )}
              </Button>
              {#if converts}
                <Button
                  color="secondary"
                  disabled={saving || status.isError || !previewReady}
                  onclick={() => save(false)}
                >
                  {$t('admin.media_encryption_schedule')}
                </Button>
              {/if}
            </div>
          {:else if showing && (assetState.phase === 'scheduled' || assetState.phase === 'error')}
            <Button disabled={saving || status.isError} onclick={() => save(true)}>
              {$t(assetState.phase === 'error' ? 'admin.media_encryption_retry' : 'admin.media_encryption_start')}
            </Button>
          {/if}
        {:else}
          <p class="text-sm">{$t('admin.media_encryption_unavailable')}</p>
        {/if}
      {:else if status.isPending}
        <p role="status">{$t('loading')}</p>
      {/if}
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>
