<script lang="ts">
  import { queryClient } from '#lib/queries/client.ts';
  import { getCandidateMemberQuery } from '#lib/queries/duplicate-candidates.query.ts';
  import { Route } from '#lib/route.ts';
  import { locale } from '#lib/stores/preferences.store.ts';
  import { getAssetMediaUrl } from '#lib/utils.ts';
  import { handleError } from '#lib/utils/handle-error.ts';
  import type { AssetResponseDto, DuplicateCandidateGroupDto } from '@immich/sdk';
  import { Button, Text } from '@immich/ui';
  import { t } from 'svelte-i18n';

  let {
    group,
    canSelect,
    isSelected,
    onSelect,
    busy,
  }: {
    group: DuplicateCandidateGroupDto;
    canSelect: (asset: AssetResponseDto) => boolean;
    isSelected: (id: string) => boolean;
    onSelect: (asset: AssetResponseDto, checked: boolean) => void;
    busy: boolean;
  } = $props();
  let extraMembers = $state<AssetResponseDto[]>([]);
  const known = $derived(new Map([...extraMembers, ...group.previews].map((asset) => [asset.id, asset])));
  const members = $derived(
    group.assetIds.flatMap((id) => {
      const asset = known.get(id);
      return asset ? [asset] : [];
    }),
  );
  const unloaded = $derived(group.assetIds.filter((id) => !known.has(id)));
  let loading = $state(false);
  const reason = $derived(
    {
      checksum: $t('duplicate_reason_checksum'),
      visual: $t('duplicate_reason_visual'),
      size: $t('duplicate_reason_size'),
      name: $t('duplicate_reason_name'),
      metadata: $t('duplicate_reason_metadata'),
    }[group.reason],
  );

  const loadMore = async () => {
    if (loading) {
      return;
    }
    loading = true;
    try {
      const ids = unloaded.slice(0, 20);
      const assets = await Promise.all(ids.map((id) => queryClient.query(getCandidateMemberQuery(id))));
      extraMembers = [...extraMembers, ...assets];
    } catch (error) {
      handleError(error, $t('duplicate_candidate_load_error'));
    } finally {
      loading = false;
    }
  };
</script>

<article class="rounded-lg border p-4">
  <Text class="mb-3">{reason} · {group.assetIds.length}</Text>
  <div class="flex flex-wrap gap-4">
    {#each members as asset (asset.id)}
      {@const selected = isSelected(asset.id)}
      <div class={['w-60 max-w-full rounded-lg border p-2', { 'border-primary bg-primary/5': selected }]}>
        {#if selected || canSelect(asset)}
          <label class="flex w-fit cursor-pointer items-center gap-2 rounded px-2 py-2 text-sm">
            <input
              type="checkbox"
              class="size-4 accent-primary"
              aria-label={$t('duplicate_candidate_select', { values: { name: asset.originalFileName } })}
              checked={selected}
              disabled={busy}
              onchange={(event) => onSelect(asset, event.currentTarget.checked)}
            />
            {$t('select')}
          </label>
        {/if}
        <a href={Route.viewAsset({ id: asset.id })} class="block overflow-hidden rounded">
          <img
            src={getAssetMediaUrl({ id: asset.id })}
            alt={asset.originalFileName}
            class="h-44 w-full object-contain"
            loading="lazy"
          />
          <Text size="small" class="mt-2 break-all">{asset.originalFileName}</Text>
          <Text size="small" color="muted">
            {new Date(asset.fileCreatedAt).toLocaleString($locale)} ·
            {asset.exifInfo?.fileSizeInByte?.toLocaleString($locale) ?? '—'} B
          </Text>
        </a>
      </div>
    {/each}
  </div>
  {#if unloaded.length > 0}
    <Button class="mt-3" size="small" disabled={loading || busy} onclick={loadMore}>
      {$t('duplicate_candidate_more')} ({members.length}/{group.assetIds.length})
    </Button>
  {/if}
</article>
