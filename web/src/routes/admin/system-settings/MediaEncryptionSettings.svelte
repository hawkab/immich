<script lang="ts">
  import { getByteUnitString } from '#lib/utils/byte-units.ts';
  import { Alert, Button } from '@immich/ui';
  import { onMount } from 'svelte';
  import { locale, t } from 'svelte-i18n';

  type Rule = {
    enabled: boolean;
    all: boolean;
    from: string | null;
    to: string | null;
    assetIds: string[];
    albumIds: string[];
  };
  type Status = {
    rule: Rule;
    scheduledAt: string;
    phase: 'scheduled' | 'running' | 'complete' | 'error';
    completedFiles?: number;
    totalFiles?: number;
    missingFiles?: number;
    externalAssets?: number;
    assetOverrideCount?: number;
  };
  type Estimate = {
    encryptFiles: number;
    decryptFiles: number;
    estimatedDeltaBytes: number;
    stagingBytes: number;
    freeBytes: number;
  };
  type Preview = { key: string } & ({ estimate: Estimate } | { error: string });

  let status = $state<Status>();
  let preview = $state<Preview>();
  let enabled = $state(true);
  let all = $state(true);
  let from = $state('');
  let to = $state('');
  let assets = $state('');
  let albums = $state('');
  let error = $state('');
  let busy = $state(false);
  const available = $derived(!!status);

  const ids = (text: string) =>
    text
      .split(/[\s,]+/)
      .filter(Boolean)
      .map((value) => value.split('?')[0].replace(/\/$/, '').split('/').at(-1)!);
  const rule = $derived({
    enabled,
    all,
    from: from || null,
    to: to || null,
    assetIds: ids(assets),
    albumIds: ids(albums),
  });
  const keyFor = ({ enabled, all, from, to, assetIds, albumIds }: Rule) =>
    JSON.stringify([enabled, all, from, to, assetIds, albumIds]);
  const ruleKey = $derived(keyFor(rule));
  const hasChanges = $derived(!!status && ruleKey !== keyFor(status.rule));
  const currentPreview = $derived(preview?.key === ruleKey ? preview : undefined);
  const projection = $derived(currentPreview && 'estimate' in currentPreview ? currentPreview.estimate : undefined);
  const previewError = $derived(currentPreview && 'error' in currentPreview ? currentPreview.error : undefined);

  async function api<T>(path = '', body?: Rule | null, signal?: AbortSignal): Promise<T> {
    const response = await fetch(`/api/admin/media-encryption${path}`, {
      ...(body === undefined ? {} : { method: 'POST' }),
      ...(body ? { body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } } : {}),
      signal,
    });
    if (!response.ok) {
      const detail = await response.json();
      throw new Error(Array.isArray(detail.message) ? detail.message.join('\n') : detail.message);
    }
    return response.json();
  }

  async function refresh(initialize = false) {
    try {
      status = await api<Status>();
      error = '';
      if (initialize) {
        enabled = status.rule.enabled;
        all = status.rule.all;
        from = status.rule.from ?? '';
        to = status.rule.to ?? '';
        assets = status.rule.assetIds.join('\n');
        albums = status.rule.albumIds.join('\n');
      }
    } catch (issue) {
      error = (issue as Error).message;
    }
  }

  async function save(start: boolean) {
    busy = true;
    try {
      await api(start ? '/start' : '/schedule', start ? null : rule);
      await refresh();
    } catch (issue) {
      error = (issue as Error).message;
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    void refresh(true);
    const interval = setInterval(() => void refresh(!status), 3000);
    return () => clearInterval(interval);
  });

  $effect(() => {
    const draft = rule;
    const key = ruleKey;
    if (!available) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const value = await api<Estimate>('/preview', draft, controller.signal);
        if (!controller.signal.aborted) {
          preview = { key, estimate: value };
        }
      } catch (issue) {
        if (!controller.signal.aborted) {
          preview = { key, error: (issue as Error).message };
        }
      }
    }, 350);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  });
</script>

{#if error}<Alert color="danger" title={error} />{/if}
{#if status}
  <div class="flex flex-col gap-4 py-4">
    <label class="flex items-center gap-2">
      <input type="checkbox" bind:checked={enabled} />
      {$t('admin.media_encryption_enabled')}
    </label>
    <label class="flex items-center gap-2">
      <input type="checkbox" bind:checked={all} disabled={!enabled} />
      {$t('admin.media_encryption_all')}
    </label>
    {#if status.assetOverrideCount}
      <p class="text-sm">
        {$t('admin.media_encryption_asset_overrides', { values: { count: status.assetOverrideCount } })}
      </p>
    {/if}
    {#if enabled && !all}
      <div class="flex flex-wrap gap-4">
        <label class="flex flex-col gap-1"
          >{$t('admin.media_encryption_from')}<input type="date" bind:value={from} /></label
        >
        <label class="flex flex-col gap-1">{$t('admin.media_encryption_to')}<input type="date" bind:value={to} /></label
        >
      </div>
      <label class="flex flex-col gap-1"
        >{$t('admin.media_encryption_assets')}<textarea bind:value={assets}></textarea></label
      >
      <label class="flex flex-col gap-1"
        >{$t('admin.media_encryption_albums')}<textarea bind:value={albums}></textarea></label
      >
    {/if}
    {#if previewError}<Alert color="warning" title={previewError} />{/if}
    {#if !currentPreview}<p class="text-sm" role="status">{$t('admin.media_encryption_calculating')}</p>{/if}
    {#if projection}
      <dl class="grid grid-cols-2 gap-2 text-sm">
        <dt>{$t('admin.media_encryption_encrypt')}</dt>
        <dd>{projection.encryptFiles}</dd>
        <dt>{$t('admin.media_encryption_decrypt')}</dt>
        <dd>{projection.decryptFiles}</dd>
        <dt>{$t('admin.media_encryption_delta')}</dt>
        <dd>
          {projection.estimatedDeltaBytes > 0 ? '+' : projection.estimatedDeltaBytes < 0 ? '−' : ''}{getByteUnitString(
            Math.abs(projection.estimatedDeltaBytes),
            $locale ?? undefined,
          )}
        </dd>
        <dt>{$t('admin.media_encryption_staging')}</dt>
        <dd>{getByteUnitString(projection.stagingBytes, $locale ?? undefined)}</dd>
      </dl>
    {/if}
    <p role="status">{$t(`admin.media_encryption_${status.phase}`)}</p>
    {#if status.phase === 'scheduled'}
      <p>{new Date(status.scheduledAt).toLocaleString($locale ?? undefined)}</p>
    {:else if status.phase === 'running'}
      <progress value={status.completedFiles ?? 0} max={Math.max(1, status.totalFiles ?? 0)}></progress>
      <p>{status.completedFiles ?? 0} / {status.totalFiles ?? 0}</p>
    {/if}
    <div class="flex flex-wrap gap-2">
      <Button onclick={() => save(false)} disabled={busy || !projection || !hasChanges}>{$t('save')}</Button>
      <Button onclick={() => save(true)} disabled={busy || hasChanges || status.phase === 'running'}>
        {$t('admin.media_encryption_start')}
      </Button>
    </div>
  </div>
{/if}
