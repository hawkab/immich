<script lang="ts">
  import type { EncryptionProgress } from '#lib/queries/media-encryption.query.ts';
  import { Icon } from '@immich/ui';
  import {
    mdiAlertCircleOutline,
    mdiClockOutline,
    mdiLockCheckOutline,
    mdiLockOpenOutline,
    mdiLockOutline,
  } from '@mdi/js';
  import { locale, t } from 'svelte-i18n';

  let {
    status,
    rule,
    showCoverage = true,
  }: { status: EncryptionProgress; rule?: string; showCoverage?: boolean } = $props();
  const number = $derived(new Intl.NumberFormat($locale ?? undefined));
  const full = $derived(!!status.managedFiles && status.encryptedFiles === status.managedFiles);
  const progress = $derived(
    status.phase === 'scheduled'
      ? mdiClockOutline
      : status.phase === 'error'
        ? mdiAlertCircleOutline
        : full
          ? mdiLockCheckOutline
          : status.encryptedFiles
            ? mdiLockOutline
            : mdiLockOpenOutline,
  );
</script>

<div class="flex items-start gap-3" role="status">
  <div class="grid size-10 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary" aria-hidden="true">
    <Icon icon={progress} size="1.25rem" />
  </div>
  <div class="min-w-0 flex-1 space-y-1">
    <p class="font-semibold">
      {#if status.phase === 'scheduled'}
        {$t('admin.media_encryption_scheduled_at', {
          values: {
            date: new Intl.DateTimeFormat($locale ?? undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(
              new Date(status.scheduledAt),
            ),
          },
        })}
      {:else if status.phase === 'running' || status.phase === 'error'}
        {$t(`admin.media_encryption_${status.phase}`)}
      {:else if full}
        {$t('admin.media_encryption_all_protected')}
      {:else if status.managedFiles === 0}
        {$t('admin.media_encryption_empty')}
      {:else if status.encryptedFiles === 0}
        {$t('admin.media_encryption_plaintext')}
      {:else}
        {$t('admin.media_encryption_coverage')}
      {/if}
    </p>
    {#if showCoverage && status.phase === 'complete' && status.managedFiles && status.encryptedFiles !== undefined}
      <p class="text-sm text-immich-fg/70 dark:text-immich-dark-fg/70">
        {$t('admin.media_encryption_protected_files', {
          values: {
            encrypted: number.format(status.encryptedFiles),
            total: number.format(status.managedFiles),
          },
        })}
      </p>
    {/if}
    {#if rule}<p class="text-sm text-immich-fg/70 dark:text-immich-dark-fg/70">{rule}</p>{/if}
    {#if status.phase === 'running' && status.totalFiles !== undefined && status.totalFiles > 0}
      <progress
        class="mt-1 h-2 w-full accent-primary"
        aria-label={$t('admin.media_encryption_running')}
        value={status.completedFiles ?? 0}
        max={status.totalFiles}
      ></progress>
      <p class="text-xs tabular-nums">
        {number.format(status.completedFiles ?? 0)} / {number.format(status.totalFiles)}
      </p>
    {/if}
  </div>
</div>
