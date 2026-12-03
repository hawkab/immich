<script lang="ts">
  import type { EncryptionFile } from '#lib/queries/media-encryption.query.ts';
  import { getAssetMediaUrl, getAssetPlaybackUrl } from '#lib/utils.ts';
  import { AssetMediaSize } from '@immich/sdk';
  import { t } from 'svelte-i18n';

  let { files, assetId }: { files: EncryptionFile[]; assetId: string } = $props();
  const order: EncryptionFile['kind'][] = ['original', 'preview', 'thumbnail', 'fullsize', 'encoded_video', 'sidecar'];
  const sorted = $derived(
    files.toSorted(
      (a, b) =>
        Number(a.assetId !== assetId) - Number(b.assetId !== assetId) ||
        order.indexOf(a.kind) - order.indexOf(b.kind) ||
        Number(a.edited) - Number(b.edited),
    ),
  );
  const sizes = {
    original: AssetMediaSize.Original,
    preview: AssetMediaSize.Preview,
    thumbnail: AssetMediaSize.Thumbnail,
    fullsize: AssetMediaSize.Fullsize,
  } as const;

  function fileUrl({ assetId: id, kind, state, edited }: EncryptionFile) {
    if (state === 'missing' || kind === 'sidecar') return;
    return kind === 'encoded_video' ? getAssetPlaybackUrl({ id }) : getAssetMediaUrl({ id, size: sizes[kind], edited });
  }
</script>

<ul class="mt-3 space-y-2 border-t border-immich-fg/15 pt-3 text-sm dark:border-immich-dark-fg/20">
  {#each sorted as file (`${file.assetId}:${file.kind}:${file.edited}`)}
    {@const href = fileUrl(file)}
    {@const kind = file.assetId !== assetId && file.kind === 'original' ? 'motion' : file.kind}
    {@const format = $t(`admin.media_encryption_file_${kind}`)}
    {@const label = file.edited ? $t('admin.media_encryption_file_edited', { values: { format } }) : format}
    <li class="flex items-baseline justify-between gap-3">
      {#if href}
        <a {href} target="_blank" rel="noopener" class="text-primary underline underline-offset-2">{label}</a>
      {:else}
        <span>{label}</span>
      {/if}
      <span class="text-end text-immich-fg/75 dark:text-immich-dark-fg/75"
        >{$t(`admin.media_encryption_file_state_${file.state}`)}</span
      >
    </li>
  {/each}
</ul>
