<script lang="ts">
  import EncryptionChoices from '#lib/components/media-encryption/EncryptionChoices.svelte';
  import EncryptionEstimateCard from '#lib/components/media-encryption/EncryptionEstimate.svelte';
  import { getAllAlbumsQuery } from '#lib/queries/album.query.ts';
  import {
    previewLibraryEncryption,
    type EncryptionEstimate,
    type EncryptionRule,
  } from '#lib/queries/media-encryption.query.ts';
  import { Alert, Button } from '@immich/ui';
  import { createQuery } from '@tanstack/svelte-query';
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';

  type Scope = 'all' | 'selected' | 'off';
  type Preview = { key: string } & ({ estimate: EncryptionEstimate } | { error: string });
  type Props = {
    saved: EncryptionRule;
    busy: boolean;
    onCancel: () => void;
    onSave: (rule: EncryptionRule, immediate: boolean) => void;
  };
  let { saved, busy, onCancel, onSave }: Props = $props();

  /* svelte-ignore state_referenced_locally (the editor is mounted with a fresh rule each time) */
  let scope = $state<Scope>(saved.enabled ? (saved.all ? 'all' : 'selected') : 'off');
  /* svelte-ignore state_referenced_locally */
  let from = $state(saved.from ?? '');
  /* svelte-ignore state_referenced_locally */
  let to = $state(saved.to ?? '');
  /* svelte-ignore state_referenced_locally */
  let assetLinks = $state(saved.assetIds.join('\n'));
  /* svelte-ignore state_referenced_locally */
  let albumIds = $state([...saved.albumIds]);
  let albumLinks = $state('');
  let albumsOpen = $state(false);
  let search = $state('');
  let preview = $state<Preview>();
  let previewAttempt = $state(0);
  let editor: HTMLDivElement;

  onMount(() => editor.querySelector<HTMLInputElement>('input:checked')?.focus());

  const readIds = (input: string) => {
    const ids = input
      .trim()
      .split(/[\s,]+/)
      .filter(Boolean)
      .map((token) => token.split(/[?#]/)[0].replace(/\/$/, '').split('/').at(-1)?.toLowerCase() ?? '');
    const invalid = ids.some((id) => !/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(id));
    return { ids: [...new Set(ids)].sort(), invalid };
  };

  const assetSelection = $derived(readIds(assetLinks));
  const pastedAlbums = $derived(readIds(albumLinks));
  const albums = $derived([...new Set([...albumIds, ...pastedAlbums.ids])].sort());
  const draft: EncryptionRule = $derived(
    scope === 'selected'
      ? {
          enabled: true,
          all: false,
          from: from || null,
          to: to || null,
          assetIds: assetSelection.ids,
          albumIds: albums,
        }
      : { ...saved, enabled: scope !== 'off', all: scope === 'all' || saved.all },
  );

  const fingerprint = (rule: EncryptionRule) =>
    JSON.stringify([
      rule.enabled,
      rule.all,
      ...(rule.enabled && !rule.all ? [rule.from, rule.to, [...rule.assetIds].sort(), [...rule.albumIds].sort()] : []),
    ]);
  const draftKey = $derived(fingerprint(draft));
  const previewKey = $derived(`${previewAttempt}:${draftKey}`);
  const changed = $derived(draftKey !== fingerprint(saved));
  const problem = $derived(
    scope !== 'selected'
      ? undefined
      : from && to && from > to
        ? 'admin.media_encryption_invalid_dates'
        : assetSelection.invalid || pastedAlbums.invalid
          ? 'admin.media_encryption_invalid_link'
          : !from && !to && !draft.assetIds.length && !draft.albumIds.length
            ? 'admin.media_encryption_select_criteria'
            : undefined,
  );
  const current = $derived(preview?.key === previewKey ? preview : undefined);
  const estimate = $derived(current && 'estimate' in current ? current.estimate : undefined);
  const showSchedule = $derived(!!estimate && (estimate.encryptFiles > 0 || estimate.decryptFiles > 0));

  const options = $derived([
    { value: 'all' as const, label: $t('admin.media_encryption_all') },
    {
      value: 'selected' as const,
      label: $t('admin.media_encryption_selected'),
      detail: $t('admin.media_encryption_selection_hint'),
    },
    { value: 'off' as const, label: $t('admin.media_encryption_off') },
  ]);

  const albumQuery = createQuery(() => ({ ...getAllAlbumsQuery(), enabled: scope === 'selected' && albumsOpen }));
  const filtered = $derived(
    (albumQuery.data ?? []).filter(({ albumName }) =>
      albumName.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
    ),
  );
  const unmatched = $derived(albumIds.filter((id) => !albumQuery.data?.some(({ id: available }) => available === id)));

  function chooseAlbum(id: string, checked: boolean) {
    albumIds = checked ? [...albumIds, id] : albumIds.filter((selected) => selected !== id);
    if (!checked && pastedAlbums.ids.includes(id)) {
      albumLinks = albumLinks
        .split(/[\s,]+/)
        .filter((token) => !readIds(token).ids.includes(id))
        .join('\n');
    }
  }

  $effect(() => {
    const rule = draft;
    const key = previewKey;
    if (!changed || problem) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const value = await previewLibraryEncryption(rule, controller.signal);
        if (!controller.signal.aborted) preview = { key, estimate: value };
      } catch (issue) {
        if (!controller.signal.aborted) preview = { key, error: (issue as Error).message };
      }
    }, 350);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  });

  function apply(immediate: boolean) {
    if (busy || problem || !changed || !estimate) return;
    onSave(draft, immediate);
  }
</script>

<div class="space-y-4" bind:this={editor}>
  <EncryptionChoices legend={$t('admin.media_encryption_scope')} {options} bind:value={scope} disabled={busy} />

  {#if scope === 'selected'}
    <fieldset disabled={busy} class="min-w-0 space-y-3">
      <legend class="mb-1 text-sm font-medium">{$t('admin.media_encryption_selection')}</legend>
      <p class="text-sm text-immich-fg/70 dark:text-immich-dark-fg/70">
        {$t('admin.media_encryption_selection_union')}
      </p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <label class="flex min-w-0 flex-col gap-1 text-sm">
          {$t('admin.media_encryption_from')}
          <input
            type="date"
            class="rounded-lg border border-immich-fg/20 px-3 py-2 dark:border-immich-dark-fg/30"
            bind:value={from}
          />
        </label>
        <label class="flex min-w-0 flex-col gap-1 text-sm">
          {$t('admin.media_encryption_to')}
          <input
            type="date"
            class="rounded-lg border border-immich-fg/20 px-3 py-2 dark:border-immich-dark-fg/30"
            bind:value={to}
          />
        </label>
      </div>
      <details bind:open={albumsOpen} class="rounded-lg border border-immich-fg/15 p-3 dark:border-immich-dark-fg/20">
        <summary class="cursor-pointer text-sm font-medium">
          {$t('admin.media_encryption_choose_albums', { values: { count: albums.length } })}
        </summary>
        {#if albumsOpen}
          <div class="mt-3 space-y-2">
            {#if albumQuery.isPending}
              <p role="status" class="text-sm">{$t('loading')}</p>
            {:else if albumQuery.isError}
              <p role="alert" class="text-sm">{$t('admin.media_encryption_albums_unavailable')}</p>
            {:else}
              <label class="flex flex-col gap-1 text-sm">
                {$t('admin.media_encryption_search_albums')}
                <input
                  type="search"
                  class="rounded-lg border border-immich-fg/20 px-3 py-2 dark:border-immich-dark-fg/30"
                  bind:value={search}
                />
              </label>
              <div class="max-h-44 space-y-1 overflow-y-auto">
                {#each filtered as album (album.id)}
                  <label class="flex cursor-pointer items-center gap-2 rounded-md p-1.5 text-sm hover:bg-primary/5">
                    <input
                      type="checkbox"
                      class="size-4 shrink-0 accent-primary"
                      checked={albums.includes(album.id)}
                      onchange={(event) => chooseAlbum(album.id, event.currentTarget.checked)}
                    />
                    <span class="min-w-0 break-words">{album.albumName}</span>
                  </label>
                {:else}
                  <p class="text-sm">{$t('admin.media_encryption_no_albums')}</p>
                {/each}
              </div>
            {/if}
          </div>
        {/if}
      </details>
      <details class="text-sm">
        <summary class="w-fit cursor-pointer text-primary">{$t('admin.media_encryption_by_link')}</summary>
        <div class="mt-2 space-y-3">
          <label class="flex flex-col gap-1">
            {$t('admin.media_encryption_assets')}
            <textarea
              rows="2"
              class="rounded-lg border border-immich-fg/20 p-2 dark:border-immich-dark-fg/30"
              bind:value={assetLinks}></textarea>
          </label>
          <label class="flex flex-col gap-1">
            {$t('admin.media_encryption_albums')}
            <textarea
              rows="2"
              class="rounded-lg border border-immich-fg/20 p-2 dark:border-immich-dark-fg/30"
              bind:value={albumLinks}></textarea>
          </label>
          {#each unmatched as id (id)}
            <label class="flex items-center gap-2 break-all">
              <input
                type="checkbox"
                class="accent-primary"
                checked
                onchange={(event) => chooseAlbum(id, event.currentTarget.checked)}
              />
              {id}
            </label>
          {/each}
        </div>
      </details>
    </fieldset>
  {/if}

  {#if problem}
    <p class="text-sm" role="status">{$t(problem)}</p>
  {:else if current && 'error' in current}
    <Alert color="warning" title={current.error} />
    <Button color="secondary" onclick={() => previewAttempt++}>{$t('admin.media_encryption_recalculate')}</Button>
  {:else if estimate}
    <EncryptionEstimateCard {estimate} />
  {:else if changed}
    <p class="text-sm" role="status">{$t('admin.media_encryption_calculating')}</p>
  {/if}

  <div class="flex flex-wrap gap-2">
    {#if changed}
      <Button disabled={busy || !!problem || !estimate} onclick={() => apply(true)}>
        {$t(estimate && !showSchedule ? 'admin.media_encryption_save_rule' : 'admin.media_encryption_apply_now')}
      </Button>
      {#if showSchedule}
        <Button color="secondary" disabled={busy} onclick={() => apply(false)}
          >{$t('admin.media_encryption_schedule')}</Button
        >
      {/if}
    {/if}
    <Button color="secondary" variant="ghost" disabled={busy} onclick={onCancel}>{$t('cancel')}</Button>
  </div>
</div>
