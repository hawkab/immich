<script lang="ts">
  import AssetMediaEncryption from '#lib/components/asset-viewer/AssetMediaEncryption.svelte';
  import ControlAppBar from '#lib/components/shared-components/ControlAppBar.svelte';
  import { assetMultiSelectManager } from '#lib/managers/asset-multi-select-manager.svelte.ts';
  import { authManager } from '#lib/managers/auth-manager.svelte.ts';
  import { queryClient } from '#lib/queries/client.ts';
  import { getIncomingPartnersQuery } from '#lib/queries/partner.query.ts';
  import { AssetVisibility } from '@immich/sdk';
  import { mdiClose } from '@mdi/js';
  import { createQuery } from '@tanstack/svelte-query';
  import type { Snippet } from 'svelte';
  import { t } from 'svelte-i18n';

  type Props = {
    children?: Snippet;
  };

  let { children }: Props = $props();

  const onClose = () => assetMultiSelectManager.clear();

  const assets = $derived(assetMultiSelectManager.assets);
  const userId = $derived(authManager.authenticated && !authManager.isSharedLink ? authManager.user.id : undefined);
  const partners = createQuery(
    () => ({
      ...getIncomingPartnersQuery(userId),
      enabled: !!userId && assets.some((asset) => asset.ownerId !== userId),
    }),
    () => queryClient,
  );
  const editableOwners = $derived(
    new Set((partners.data ?? []).filter((partner) => partner.canEdit).map(({ id }) => id)),
  );
  const editable = $derived(
    !!userId &&
      assets.length > 0 &&
      assets.every(
        (asset) =>
          !asset.isTrashed &&
          (asset.ownerId === userId ||
            (editableOwners.has(asset.ownerId) &&
              [AssetVisibility.Timeline, AssetVisibility.Hidden].includes(asset.visibility))),
      ),
  );
  const ids = $derived(assets.map(({ id }) => id));
</script>

<ControlAppBar {onClose} backIcon={mdiClose}>
  {#snippet leading()}
    <div class="font-medium text-primary">
      <p class="block sm:hidden">{assets.length}</p>
      <p class="hidden sm:block">{$t('selected_count', { values: { count: assets.length } })}</p>
    </div>
  {/snippet}
  {#snippet trailing()}
    {#if editable}
      {#key ids.join(',')}<AssetMediaEncryption assetIds={ids} />{/key}
    {/if}
    {@render children?.()}
  {/snippet}
</ControlAppBar>
