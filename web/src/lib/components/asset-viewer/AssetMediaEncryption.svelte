<script lang="ts">
  import { getByteUnitString } from '#lib/utils/byte-units.ts';
  import { Alert, Button, IconButton } from '@immich/ui';
  import { mdiLockOutline } from '@mdi/js';
  import { createQuery } from '@tanstack/svelte-query';
  import { Popover } from 'bits-ui';
  import { locale, t } from 'svelte-i18n';

  type Mode = 'encrypted' | 'plaintext' | 'inherit';
  type State = {
    available: boolean;
    mode: Mode | null;
    phase: 'scheduled' | 'running' | 'complete' | 'error';
    scheduledAt: string;
    encryptedFiles: number;
    managedFiles: number;
    estimatedDeltaBytes: number;
    remainingFiles: number;
    stagingBytes: number;
  };

  let { assetIds }: { assetIds: string[] } = $props();
  let open = $state(false);
  let draft = $state<Mode>();
  let saving = $state(false);
  let error = $state('');

  async function send<T>(action: string, extra?: object, signal?: AbortSignal): Promise<T> {
    const response = await fetch(`/api/media-encryption/assets/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assetIds, ...extra }),
      signal,
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(Array.isArray(data.message) ? data.message.join('\n') : data.message);
    }
    return data;
  }

  const status = createQuery(() => ({
    queryKey: ['asset-media-encryption', assetIds],
    queryFn: ({ signal }) => send<State>('status', undefined, signal),
    enabled: open,
    refetchInterval: ({ state }) => (['scheduled', 'running'].includes(state.data?.phase ?? '') ? 3000 : false),
  }));
  const mode = $derived(draft ?? status.data?.mode ?? undefined);
  const changed = $derived(!!draft && !!status.data && draft !== status.data.mode);
  const preview = createQuery(() => ({
    queryKey: ['asset-media-encryption-preview', assetIds, mode],
    queryFn: ({ signal }) => send<State>('preview', { mode }, signal),
    enabled: open && changed && !!status.data?.available,
  }));

  async function save(immediate: boolean) {
    if (!mode) return;
    saving = true;
    error = '';
    try {
      await send('schedule', { mode, immediate });
      await status.refetch();
      draft = undefined;
    } catch (issue) {
      error = (issue as Error).message;
    } finally {
      saving = false;
    }
  }

  const message = $derived(error || status.error?.message || (changed ? preview.error?.message : '') || '');
</script>

<Popover.Root
  bind:open
  onOpenChange={(value) => {
    if (!value) draft = undefined;
  }}
>
  <Popover.Trigger>
    {#snippet child({ props })}
      <IconButton
        {...props}
        icon={mdiLockOutline}
        aria-label={$t('admin.media_encryption_title')}
        title={$t('admin.media_encryption_title')}
      />
    {/snippet}
  </Popover.Trigger>
  <Popover.Portal>
    <Popover.Content
      side="bottom"
      align="end"
      sideOffset={8}
      collisionPadding={16}
      aria-label={$t('admin.media_encryption_title')}
      class="z-70 w-[min(28rem,calc(100vw-2rem))] space-y-3 rounded-xl border border-gray-500 bg-immich-bg p-5 text-immich-fg shadow-xl dark:bg-immich-dark-bg dark:text-immich-dark-fg"
    >
      <h2 class="font-semibold">{$t('admin.media_encryption_title')}</h2>
      {#if message}<Alert color="danger" title={message} />{/if}
      {#if status.data}
        {@const state = status.data}
        <p role="status">{$t(`admin.media_encryption_${state.phase}`)}</p>
        <p>
          {$t('admin.media_encryption_protected_files', {
            values: { encrypted: state.encryptedFiles, total: state.managedFiles },
          })}
        </p>
        {#if state.phase === 'scheduled'}<p>{new Date(state.scheduledAt).toLocaleString($locale ?? undefined)}</p>{/if}
        {#if state.available}
          <label class="flex flex-col gap-1">
            {$t('admin.media_encryption_asset_policy')}
            <select
              class="rounded border p-1"
              value={mode ?? ''}
              onchange={(event) => (draft = event.currentTarget.value as Mode)}
            >
              {#if !mode}<option value="" disabled>{$t('admin.media_encryption_asset_mixed')}</option>{/if}
              <option value="inherit">{$t('admin.media_encryption_asset_inherit')}</option>
              <option value="encrypted">{$t('admin.media_encryption_asset_encrypt')}</option>
              <option value="plaintext">{$t('admin.media_encryption_asset_decrypt')}</option>
            </select>
          </label>
          {#if changed && preview.data}
            {@const delta = preview.data.estimatedDeltaBytes}
            <p>
              {$t('admin.media_encryption_delta')} · {delta > 0 ? '+' : delta < 0 ? '−' : ''}{getByteUnitString(
                Math.abs(delta),
                $locale ?? undefined,
              )}
            </p>
            <p>
              {$t('admin.media_encryption_staging')} · {getByteUnitString(
                preview.data.stagingBytes,
                $locale ?? undefined,
              )}
            </p>
          {:else if changed && preview.isFetching}
            <p role="status">{$t('admin.media_encryption_calculating')}</p>
          {/if}
          <div class="flex flex-wrap gap-2">
            <Button disabled={saving || !changed || !preview.data} onclick={() => save(false)}>{$t('save')}</Button>
            <Button
              disabled={!mode || saving || (changed ? !preview.data : !['scheduled', 'error'].includes(state.phase))}
              onclick={() => save(true)}>{$t('admin.media_encryption_start')}</Button
            >
          </div>
        {:else}
          <p>{$t('admin.media_encryption_unavailable')}</p>
        {/if}
      {:else if status.isPending}
        <p role="status">{$t('loading')}</p>
      {/if}
    </Popover.Content>
  </Popover.Portal>
</Popover.Root>
