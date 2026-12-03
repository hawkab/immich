import AssetMediaEncryption from '#lib/components/asset-viewer/AssetMediaEncryption.svelte';
import { authManager } from '#lib/managers/auth-manager.svelte.ts';
import { queryClient } from '#lib/queries/client.ts';
import { factory } from '#test/unit/factories.ts';
import { test } from '#test/unit/fixtures.ts';
import QueryComponentHost from '#test/unit/mocks/QueryComponentHost.svelte';
import { AssetVisibility } from '@immich/sdk';
import { afterEach, expect, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import { page, userEvent } from 'vitest/browser';
import '../../../app.css';
import MediaEncryptionSettings from './MediaEncryptionSettings.svelte';

const key = (part: string) => 'admin.media_encryption_' + part;
const button = (part: string) => page.getByRole('button', { name: key(part) });
const radio = (part: string) => page.getByRole('radio', { name: key(part) });
const rule = { enabled: true, all: true, from: null, to: null, assetIds: [], albumIds: [] };
const status = { rule, phase: 'complete', managedFiles: 120, encryptedFiles: 120, scheduledAt: '2026-12-03T08:00:00Z' };
const estimate = { encryptFiles: 0, decryptFiles: 80, estimatedDeltaBytes: -512, stagingBytes: 2048 };

function mockInternal(run: (path: string, body: unknown) => object | Promise<object>) {
  const prior = globalThis.fetch;
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (!url.pathname.includes('/media-encryption')) return prior(input, init);
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
    return Response.json(await run(url.pathname, body));
  });
}

afterEach(() => {
  authManager.reset();
  vi.restoreAllMocks();
  queryClient.clear();
});

test('picks an eligible day group and partner video as one exception batch', async ({ api, data }) => {
  authManager.setUser(data.user);
  authManager.setPreferences(factory.preferences());
  const partner = factory.user();
  const other = factory.user();
  const ids = [
    '7d97409f-d330-4107-891c-ad521f4212a9',
    '7d97409f-d330-4107-891c-ad521f4212aa',
    '7d97409f-d330-4107-891c-ad521f4212ab',
    '7d97409f-d330-4107-891c-ad521f4212ac',
  ];
  const dates = ['2026-03-05', '2026-03-05', '2026-03-01', '2026-03-01'].map((day) => day + 'T12:00:00Z');
  api.on({
    getPartners: () => ({
      json: [
        { ...partner, canEdit: true },
        { ...other, canEdit: false },
      ],
    }),
    getTimeBuckets: () => ({ json: [{ timeBucket: '2026-03-01', count: ids.length }] }),
    getTimeBucket: () => ({
      json: {
        id: ids,
        ownerId: [data.user.id, data.user.id, partner.id, other.id],
        ratio: ids.map(() => 1.5),
        visibility: ids.map(() => AssetVisibility.Timeline),
        isFavorite: ids.map(() => false),
        isTrashed: ids.map(() => false),
        isImage: [true, true, false, false],
        thumbhash: ids.map(() => null),
        createdAt: dates,
        fileCreatedAt: dates,
        localOffsetHours: ids.map(() => 0),
        duration: [null, null, 2000, 1000],
        projectionType: ids.map(() => null),
        livePhotoVideoId: ids.map(() => null),
      },
    }),
  });
  const requests = vi.fn((path: string) => {
    if (path.endsWith('/exceptions')) return [{ id: ids[1], name: 'Already excluded.jpg', phase: 'complete' }];
    return path.endsWith('/preview') ? estimate : status;
  });
  mockInternal(requests);
  await render(QueryComponentHost, {
    props: { component: MediaEncryptionSettings, props: {}, client: queryClient },
  });
  await page.getByText(key('exceptions'), { exact: true }).click();
  await button('gallery_open').click();
  const tile = (id: string) =>
    [...document.querySelectorAll<HTMLElement>(`[data-asset="${id}"]`)].find((element) =>
      element.checkVisibility({ visibilityProperty: true }),
    );
  await expect.element(page.getByText(key('gallery_excluded'), { exact: true })).toBeVisible();
  await expect.element(page.getByText(key('gallery_unavailable'), { exact: true })).toBeVisible();
  await page.getByTestId('select-day').first().click();
  await userEvent.click(tile(ids[2])!);
  await page.getByRole('button', { name: 'selected · 2' }).click();
  await expect.poll(() => !!tile(ids[0]) && !!tile(ids[2]) && !tile(ids[1])).toBe(true);
  await page.getByRole('button', { name: key('exception_add') + ' · 2' }).click();
  await expect.element(page.getByRole('dialog')).not.toBeInTheDocument();
  await expect.element(button('gallery_open')).toHaveFocus();
  expect(requests).toHaveBeenCalledWith('/api/media-encryption/assets/schedule', {
    assetIds: [ids[0], ids[2]],
    mode: 'plaintext',
    immediate: true,
  });
});

test('shows finished coverage and cancels a preview without writing a rule', async () => {
  const requests = vi.fn((path: string) => (path.endsWith('/preview') ? estimate : status));
  mockInternal(requests);
  await render(QueryComponentHost, { props: { component: MediaEncryptionSettings, props: {}, client: queryClient } });

  await expect.element(page.getByText(key('all_protected'))).toBeVisible();
  await expect.element(button('start')).not.toBeInTheDocument();
  await button('edit_rule').click();
  await radio('off').click();
  await expect.element(page.getByText(key('will_decrypt'))).toBeVisible();
  await page.getByRole('button', { name: 'cancel', exact: true }).click();

  await expect.element(page.getByText(key('all_protected'))).toBeVisible();
  expect(requests.mock.calls.map(([path]) => path)).toEqual([
    '/api/admin/media-encryption',
    '/api/admin/media-encryption/preview',
  ]);
});

test('retains album selections across search and applies the draft in one request', async ({ api }) => {
  const first = factory.album({ albumName: 'Beach' });
  const second = factory.album({ albumName: 'Winter' });
  api.on({ getAllAlbums: () => ({ json: [first, second] }) });
  let active: object = status;
  const requests = vi.fn((path: string, body: unknown) => {
    if (path.endsWith('/preview')) return estimate;
    if (path.endsWith('/apply'))
      active = { ...status, rule: body, phase: 'running', totalFiles: 80, completedFiles: 4 };
    return active;
  });
  mockInternal(requests);
  await render(QueryComponentHost, { props: { component: MediaEncryptionSettings, props: {}, client: queryClient } });
  await button('edit_rule').click();
  await radio('selected').click();
  await expect.element(page.getByText(key('select_criteria'))).toBeVisible();
  await page.getByText(key('choose_albums')).click();
  await page.getByRole('checkbox', { name: 'Beach' }).click();
  await page.getByRole('searchbox', { name: key('search_albums') }).fill('Winter');
  await page.getByRole('checkbox', { name: 'Winter' }).click();
  await expect.element(page.getByText(key('will_decrypt'))).toBeVisible();
  await button('apply_now').click();

  await expect.element(page.getByRole('progressbar')).toHaveValue(4);
  await expect.element(page.getByText(key('protected_files'))).not.toBeInTheDocument();
  expect(requests.mock.calls.filter(([path]) => path.endsWith('/apply') || path.endsWith('/start'))).toEqual([
    ['/api/admin/media-encryption/apply', { ...rule, all: false, albumIds: [first.id, second.id].sort() }],
  ]);
});

test('shows storage state before editing and queues a selected file rule', async () => {
  const id = '7d97409f-d330-4107-891c-ad521f4212a9';
  let asset = {
    ...status,
    managedFiles: 3,
    encryptedFiles: 3,
    mode: 'inherit',
    available: true,
    remainingFiles: 0,
    files: ['preview', 'original', 'thumbnail'].map((kind) => ({
      assetId: id,
      kind,
      state: 'encrypted',
      edited: false,
    })),
  };
  const requests = vi.fn((path: string, body: unknown) => {
    if (path.endsWith('/preview')) return estimate;
    if (path.endsWith('/schedule')) asset = { ...asset, mode: 'plaintext', phase: 'scheduled', remainingFiles: 80 };
    return asset;
  });
  mockInternal(requests);
  await render(QueryComponentHost, {
    props: { component: AssetMediaEncryption, props: { assetIds: [id] }, client: queryClient },
  });
  await button('asset_title').click();
  await expect.element(page.getByRole('dialog', { name: key('asset_title') })).toBeVisible();
  await expect.element(page.getByText(key('all_protected'))).toBeVisible();
  await expect.element(page.getByText(key('protected_files'))).not.toBeInTheDocument();
  for (const [kind, path] of [
    ['original', '/original'],
    ['preview', '/thumbnail?size=preview'],
    ['thumbnail', '/thumbnail?size=thumbnail'],
  ]) {
    await expect
      .element(page.getByRole('link', { name: key('file_' + kind) }))
      .toHaveAttribute('href', expect.stringContaining('/assets/' + id + path));
  }
  await expect.element(page.getByText(key('file_state_encrypted')).first()).toBeVisible();
  await expect.element(button('apply_now')).not.toBeInTheDocument();
  await radio('asset_decrypt').click();
  await expect.element(page.getByText(key('will_decrypt'))).toBeVisible();
  await button('schedule').click();
  await expect.element(page.getByText(key('scheduled_at'))).toBeVisible();
  expect(requests).toHaveBeenCalledWith('/api/media-encryption/assets/schedule', {
    assetIds: [id],
    mode: 'plaintext',
    immediate: false,
  });
});

test('adds an exception by link then restores the library rule', async () => {
  const id = '7d97409f-d330-4107-891c-ad521f4212a9';
  let excluded = false;
  const requests = vi.fn((path: string, body: unknown) => {
    if (path.endsWith('/exceptions')) return excluded ? [{ id, name: 'Photo.jpg' }] : [];
    if (path.endsWith('/preview')) return estimate;
    if (path.endsWith('/schedule')) excluded = (body as { mode: string }).mode === 'plaintext';
    return status;
  });
  mockInternal(requests);
  await render(QueryComponentHost, { props: { component: MediaEncryptionSettings, props: {}, client: queryClient } });
  await page.getByText(key('exceptions'), { exact: true }).click();
  await expect.element(page.getByText(key('exceptions_empty'))).toBeVisible();
  await expect.element(button('gallery_open')).toBeVisible();
  await page.getByText(key('by_link'), { exact: true }).click();
  await page.getByRole('textbox', { name: key('exception_links') }).fill('https://immich.example/photos/' + id);
  await expect.element(button('exception_add')).toBeEnabled();
  await button('exception_add').click();
  await expect.element(page.getByRole('link', { name: 'Photo.jpg' })).toHaveAttribute('href', '/photos/' + id);
  await button('exception_restore_named').click();
  await expect.element(page.getByText(key('exceptions_empty'))).toBeVisible();
  expect(requests.mock.calls.filter(([path]) => path.endsWith('/schedule'))).toEqual([
    ['/api/media-encryption/assets/schedule', { assetIds: [id], mode: 'plaintext', immediate: true }],
    ['/api/media-encryption/assets/schedule', { assetIds: [id], mode: 'inherit', immediate: true }],
  ]);
});
