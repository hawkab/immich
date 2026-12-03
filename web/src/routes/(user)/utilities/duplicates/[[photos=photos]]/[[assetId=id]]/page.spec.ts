import { Route } from '#lib/route.ts';
import { factory } from '#test/unit/factories.ts';
import { test } from '#test/unit/fixtures.ts';
import { Reason, type DuplicateCandidatesResponseDto } from '@immich/sdk';
import { expect } from 'vitest';
import { page } from 'vitest/browser';
import Page from './+page.svelte';
import { load } from './+page.ts';

test('shared content candidates are visible without deletion or resolve controls', async ({
  api,
  data,
  render,
  router,
}) => {
  const partner = factory.user();
  const first = factory.asset({ ownerId: partner.id, originalFileName: 'first.jpg' });
  const second = factory.asset({ ownerId: partner.id, originalFileName: 'second.jpg' });
  data.addAssets([first, second]);
  const response: DuplicateCandidatesResponseDto = {
    groups: [
      { key: 'checksum:sample', reason: Reason.Checksum, assetIds: [first.id, second.id], previews: [first, second] },
    ],
    totalGroups: 2,
    page: 1,
    nextPage: 2,
    readOnly: true,
  };
  api.on({
    getDuplicateCandidates: () => ({ json: response }),
    getPartners: () => ({ json: [] }),
  });
  await router.goto(Route.duplicatesUtility());
  await render(Page, load);
  await expect.element(page.getByText('first.jpg', { exact: true })).toBeVisible();
  await expect.element(page.getByText('duplicate_candidate_scope')).toBeVisible();
  await expect.element(page.getByRole('checkbox')).not.toBeInTheDocument();
  await expect.element(page.getByRole('button', { name: 'resolve_duplicates', exact: true })).not.toBeInTheDocument();
  await expect.element(page.getByRole('button', { name: 'keep_all', exact: true })).not.toBeInTheDocument();
  await page.getByRole('button', { name: 'next', exact: true }).click();
  expect(router.url.searchParams.get('page')).toBe('2');
  expect(router.url.searchParams.get('mode')).toBe('content');
});

test('moves only marked copies from different candidate groups to trash in one request', async ({
  api,
  data,
  render,
  router,
}) => {
  const partner = factory.user();
  const blocked = factory.user();
  const first = factory.asset({ ownerId: data.user.id, originalFileName: 'own duplicate.jpg' });
  const second = factory.asset({ ownerId: partner.id, originalFileName: 'partner duplicate.jpg' });
  const original = factory.asset({ ownerId: data.user.id, originalFileName: 'keep.jpg' });
  const readOnly = factory.asset({ ownerId: blocked.id, originalFileName: 'view only.jpg' });
  const assets = [first, second, original, readOnly];
  data.addAssets(assets);
  const group = (key: string, previews: typeof assets) => ({
    key,
    reason: Reason.Size,
    assetIds: previews.map(({ id }) => id),
    previews,
  });
  let groups = [group('size:one', [first, original]), group('size:two', [second, original, readOnly])];
  api.on({
    getPartners: () => ({
      json: [
        { ...partner, canDelete: true, canEdit: false, inTimeline: true },
        { ...blocked, canDelete: false, canEdit: true, inTimeline: true },
      ],
    }),
    getDuplicateCandidates: () => ({
      json: { groups, totalGroups: groups.length, page: 1, nextPage: null, readOnly: true },
    }),
    deleteAssets: ({ body }) => {
      groups = groups
        .map(({ key, previews }) =>
          group(
            key,
            previews.filter(({ id }) => !body.ids.includes(id)),
          ),
        )
        .filter(({ assetIds }) => assetIds.length > 1);
      return { status: 204 };
    },
  });
  await router.goto(Route.duplicatesUtility({ mode: 'size' }));
  await render(Page, load);
  await expect.element(page.getByText('view only.jpg', { exact: true })).toBeVisible();
  await expect.element(page.getByRole('checkbox', { name: /view only/ })).not.toBeInTheDocument();
  const checkboxes = page.getByRole('checkbox', { name: 'duplicate_candidate_select', exact: true });
  await expect.element(checkboxes.nth(3)).toBeVisible();
  await checkboxes.nth(0).click();
  await checkboxes.nth(2).click();
  await page.getByRole('button', { name: 'duplicate_candidate_trash_selected', exact: true }).click();
  await expect.element(page.getByText('keep.jpg', { exact: true })).toBeVisible();
  await expect.element(page.getByText('own duplicate.jpg', { exact: true })).not.toBeInTheDocument();
  await expect.element(page.getByText('partner duplicate.jpg', { exact: true })).not.toBeInTheDocument();
  await expect
    .element(page.getByRole('button', { name: 'duplicate_candidate_trash_selected' }))
    .not.toBeInTheDocument();
  expect(api.deleteAssets.calls).toHaveLength(1);
  expect(api.deleteAssets).toHaveBeenCalledWith({ body: { ids: [first.id, second.id], force: false } });
});

for (const mode of ['size', 'name', 'metadata'] as const) {
  test(`file comparison uses the requested ${mode} mode`, async ({ api, render, router }) => {
    await router.goto(Route.duplicatesUtility({ mode }));
    await render(Page, load);
    expect(api.getDuplicateCandidates).toHaveBeenCalledWith({ params: { mode, page: 1 } });
    await expect.element(page.getByText('no_duplicates_found', { exact: true })).toBeVisible();
  });
}
