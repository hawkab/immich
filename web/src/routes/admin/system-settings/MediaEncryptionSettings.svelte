<script lang="ts">
  import EncryptionProgress from '#lib/components/media-encryption/EncryptionProgress.svelte';
  import {
    getLibraryEncryptionStatus,
    saveLibraryEncryption,
    startSavedEncryption,
    type EncryptionRule,
  } from '#lib/queries/media-encryption.query.ts';
  import { Alert, Button } from '@immich/ui';
  import { createQuery } from '@tanstack/svelte-query';
  import { tick } from 'svelte';
  import { t } from 'svelte-i18n';
  import MediaEncryptionExceptions from './MediaEncryptionExceptions.svelte';
  import MediaEncryptionRuleEditor from './MediaEncryptionRuleEditor.svelte';

  const query = createQuery(getLibraryEncryptionStatus);
  const status = $derived(query.data);
  let editing = $state<EncryptionRule>();
  let busy = $state(false);
  let writeError = $state('');
  const editId = $props.id();

  async function focusEdit() {
    await tick();
    document.getElementById(editId)?.focus();
  }

  function cancelEdit() {
    editing = undefined;
    writeError = '';
    void focusEdit();
  }

  async function submit(action: () => Promise<unknown>) {
    if (busy) return;
    busy = true;
    writeError = '';
    try {
      await action();
      editing = undefined;
    } catch (error) {
      writeError = (error as Error).message;
    } finally {
      await query.refetch();
      busy = false;
      if (!editing) await focusEdit();
    }
  }

  const save = (rule: EncryptionRule, immediate: boolean) => submit(() => saveLibraryEncryption(rule, immediate));
</script>

<div class="space-y-4 py-4">
  {#if writeError}<Alert color="danger" title={writeError} />{/if}
  {#if query.error}
    <Alert color="warning" title={$t('admin.media_encryption_status_error')} />
    <Button color="secondary" disabled={query.isFetching} onclick={() => query.refetch()}
      >{$t('admin.media_encryption_refresh')}</Button
    >
  {/if}

  {#if status}
    <div class="space-y-3 rounded-xl border border-immich-fg/15 p-4 dark:border-immich-dark-fg/20">
      <EncryptionProgress
        {status}
        rule={$t(
          status.rule.enabled
            ? status.rule.all
              ? 'admin.media_encryption_rule_all'
              : 'admin.media_encryption_rule_selected'
            : 'admin.media_encryption_rule_off',
        )}
      />
      {#if status.assetOverrideCount}
        <p class="text-sm">
          {$t('admin.media_encryption_asset_overrides', { values: { count: status.assetOverrideCount } })}
        </p>
      {/if}
      {#if status.missingFiles}
        <p class="text-sm">{$t('admin.media_encryption_missing', { values: { count: status.missingFiles } })}</p>
      {/if}
      {#if status.externalAssets}
        <p class="text-sm">{$t('admin.media_encryption_external', { values: { count: status.externalAssets } })}</p>
      {/if}
      {#if !editing}
        <div class="flex flex-wrap gap-2">
          {#if status.phase === 'scheduled' || status.phase === 'error'}
            <Button disabled={busy || query.isError} onclick={() => submit(startSavedEncryption)}>
              {$t(status.phase === 'error' ? 'admin.media_encryption_retry' : 'admin.media_encryption_start')}
            </Button>
          {/if}
          <Button
            id={editId}
            color={status.phase === 'scheduled' || status.phase === 'error' ? 'secondary' : 'primary'}
            disabled={busy || query.isError}
            onclick={() => {
              editing = status.rule;
              writeError = '';
            }}>{$t('admin.media_encryption_edit_rule')}</Button
          >
        </div>
      {/if}
    </div>
    {#if editing}
      <MediaEncryptionRuleEditor saved={editing} {busy} onSave={save} onCancel={cancelEdit} />
    {/if}
    <MediaEncryptionExceptions />
  {:else if query.isPending}
    <p role="status">{$t('loading')}</p>
  {/if}
</div>
