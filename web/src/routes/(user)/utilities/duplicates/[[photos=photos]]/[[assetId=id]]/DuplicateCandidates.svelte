<script lang="ts">
  import { authManager } from '#lib/managers/auth-manager.svelte.ts';
  import AssetDeleteConfirmModal from '#lib/modals/AssetDeleteConfirmModal.svelte';
  import { queryClient } from '#lib/queries/client.ts';
  import type { CandidateMode } from '#lib/queries/duplicate-candidates.query.ts';
  import { getIncomingPartnersQuery } from '#lib/queries/partner.query.ts';
  import { Route } from '#lib/route.ts';
  import { handlePromiseError } from '#lib/utils.ts';
  import { deleteAssets } from '#lib/utils/actions.ts';
  import { getAssetDeletionPlan } from '#lib/utils/asset-deletion.ts';
  import { handleError } from '#lib/utils/handle-error.ts';
  import { toTimelineAsset } from '#lib/utils/timeline-util.ts';
  import type { AssetResponseDto, DuplicateCandidatesResponseDto } from '@immich/sdk';
  import { Button, Text, modalManager, toastManager } from '@immich/ui';
  import { mdiTrashCanOutline } from '@mdi/js';
  import { createQuery } from '@tanstack/svelte-query';
  import { t } from 'svelte-i18n';
  import { SvelteMap, SvelteSet } from 'svelte/reactivity';
  import { goto } from '$app/navigation';
  import CandidateGroup from './CandidateGroup.svelte';

  let {
    data,
    mode,
    trashEnabled,
    onRefresh,
  }: {
    data: DuplicateCandidatesResponseDto;
    mode: CandidateMode;
    trashEnabled: boolean;
    onRefresh: () => Promise<void>;
  } = $props();

  const marked = new SvelteMap<string, AssetResponseDto>();
  const removed = new SvelteSet<string>();
  const userId = $derived(authManager.authenticated ? authManager.user.id : undefined);
  const partners = createQuery(() => ({
    ...getIncomingPartnersQuery(userId),
    enabled: !!userId && !authManager.isSharedLink && trashEnabled,
  }));
  const groups = $derived(
    removed.size
      ? data.groups
          .map((group) => ({
            ...group,
            assetIds: group.assetIds.filter((id) => !removed.has(id)),
            previews: group.previews.filter(({ id }) => !removed.has(id)),
          }))
          .filter(({ assetIds }) => assetIds.length > 1)
      : data.groups,
  );
  const selected = $derived([...marked.values()].map(toTimelineAsset));
  const plan = $derived(
    getAssetDeletionPlan(selected, userId, partners.data ?? [], trashEnabled, false, authManager.isSharedLink),
  );
  let busy = $state(false);

  function canSelect(asset: AssetResponseDto) {
    return (
      !asset.isTrashed &&
      !!getAssetDeletionPlan(
        [toTimelineAsset(asset)],
        userId,
        partners.data ?? [],
        trashEnabled,
        false,
        authManager.isSharedLink,
      )
    );
  }

  function mark(asset: AssetResponseDto, checked: boolean) {
    if (busy) return;
    if (checked && canSelect(asset)) marked.set(asset.id, asset);
    if (!checked) marked.delete(asset.id);
  }

  async function deleteMarked() {
    if (busy || !plan) return;
    busy = true;
    const assets = plan.assets;
    const actor = userId;
    try {
      const grants = assets.some(({ ownerId }) => ownerId !== actor)
        ? await queryClient.fetchQuery(getIncomingPartnersQuery(actor))
        : [];
      const checked = getAssetDeletionPlan(assets, userId, grants, trashEnabled, false, authManager.isSharedLink);
      if (actor !== userId || !checked) {
        toastManager.danger($t('errors.unable_to_delete_assets'));
        return;
      }
      if (checked.force && !(await modalManager.show(AssetDeleteConfirmModal, { size: assets.length }))) return;
      let completed = false;
      await deleteAssets(
        checked.force,
        (ids) => {
          for (const id of ids) {
            removed.add(id);
            marked.delete(id);
          }
          completed = true;
        },
        assets,
        (restored) => {
          for (const { id } of restored) removed.delete(id);
          handlePromiseError(onRefresh());
        },
      );
      if (completed) await onRefresh();
    } catch (error) {
      handleError(error, $t('errors.unable_to_delete_assets'));
    } finally {
      busy = false;
    }
  }
</script>

<Text size="small" color="muted" class="mb-5">{$t('duplicate_candidate_scope')}</Text>
{#if marked.size}
  <div
    class="sticky top-0 z-10 mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-immich-bg p-3 dark:bg-immich-dark-bg"
  >
    <Text size="small" aria-live="polite">{$t('selected_count', { values: { count: marked.size } })}</Text>
    <div class="flex flex-wrap gap-2">
      <Button size="small" color="secondary" disabled={busy} onclick={() => marked.clear()}>{$t('deselect_all')}</Button
      >
      <Button
        size="small"
        color="danger"
        leadingIcon={mdiTrashCanOutline}
        disabled={busy || !plan}
        onclick={deleteMarked}
      >
        {$t(trashEnabled ? 'duplicate_candidate_trash_selected' : 'duplicate_candidate_delete_selected', {
          values: { count: marked.size },
        })}
      </Button>
    </div>
  </div>
{/if}
<div class="grid gap-5">
  {#each groups as group (group.key)}
    <CandidateGroup {group} {canSelect} isSelected={(id) => marked.has(id)} onSelect={mark} {busy} />
  {:else}
    <Text>{$t('no_duplicates_found')}</Text>
  {/each}
</div>
<div class="mt-6 flex justify-center gap-4">
  <Button
    disabled={busy || data.page <= 1}
    onclick={() => goto(Route.duplicatesUtility({ mode, page: data.page - 1 }))}
  >
    {$t('previous')}
  </Button>
  <Text>{data.page}</Text>
  <Button
    disabled={busy || data.nextPage === null}
    onclick={() => data.nextPage && goto(Route.duplicatesUtility({ mode, page: data.nextPage }))}
  >
    {$t('next')}
  </Button>
</div>
