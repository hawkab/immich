import { queryClient } from '#lib/queries/client.ts';
import { queryOptions } from '@tanstack/svelte-query';

export type EncryptionMode = 'encrypted' | 'plaintext' | 'inherit';

export type EncryptionRule = {
  enabled: boolean;
  all: boolean;
  from: string | null;
  to: string | null;
  assetIds: string[];
  albumIds: string[];
};

export type EncryptionProgress = {
  phase: 'scheduled' | 'running' | 'complete' | 'error';
  scheduledAt: string;
  managedFiles?: number;
  encryptedFiles?: number;
  missingFiles?: number;
  totalFiles?: number;
  completedFiles?: number;
};

type LibraryStatus = EncryptionProgress & {
  rule: EncryptionRule;
  externalAssets?: number;
  assetOverrideCount?: number;
};

type AssetStatus = EncryptionProgress & {
  available: boolean;
  mode: EncryptionMode | null;
  remainingFiles: number;
  files?: EncryptionFile[];
};

export type EncryptionFile = {
  assetId: string;
  kind: 'original' | 'preview' | 'thumbnail' | 'fullsize' | 'sidecar' | 'encoded_video';
  edited: boolean;
  state: 'encrypted' | 'plaintext' | 'missing';
};

export type EncryptionException = {
  id: string;
  name: string;
  phase?: EncryptionProgress['phase'] | 'encrypted';
};

export type EncryptionEstimate = {
  encryptFiles: number;
  decryptFiles: number;
  estimatedDeltaBytes: number;
  stagingBytes: number;
};

const library = '/api/admin/media-encryption';
const selection = '/api/media-encryption/assets';

async function request<T>(url: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    signal,
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => undefined);
    const message = detail?.message;
    throw new Error(Array.isArray(message) ? message.join('\n') : message || response.statusText);
  }
  return response.json();
}

const pollActive = (state?: EncryptionProgress) =>
  state?.phase === 'running' || state?.phase === 'scheduled' ? 3000 : false;

export const getLibraryEncryptionStatus = () =>
  queryOptions({
    queryKey: ['media-encryption', 'library', 'status'],
    queryFn: ({ signal }) => request<LibraryStatus>(library, undefined, signal),
    refetchInterval: ({ state }) => pollActive(state.data),
    retry: false,
  });

export const getEncryptionExceptions = () =>
  queryOptions({
    queryKey: ['media-encryption', 'library', 'exceptions'],
    queryFn: ({ signal }) => request<EncryptionException[]>(library + '/exceptions', undefined, signal),
    refetchInterval: ({ state }) =>
      state.data?.some(({ phase }) => phase === 'running' || phase === 'scheduled') ? 3000 : false,
    retry: false,
  });

export function previewLibraryEncryption(rule: EncryptionRule, signal: AbortSignal) {
  return request<EncryptionEstimate>(library + '/preview', rule, signal);
}

export function saveLibraryEncryption(rule: EncryptionRule, immediate: boolean) {
  return request(library + (immediate ? '/apply' : '/schedule'), rule);
}

export function startSavedEncryption() {
  return request(library + '/start', {});
}

export const getAssetEncryptionStatus = (assetIds: string[]) =>
  queryOptions({
    queryKey: ['media-encryption', 'assets', 'status', assetIds],
    queryFn: ({ signal }) => request<AssetStatus>(selection + '/status', { assetIds }, signal),
    refetchInterval: ({ state }) => pollActive(state.data),
    retry: false,
  });

export const getAssetEncryptionPreview = (assetIds: string[], mode?: EncryptionMode) =>
  queryOptions({
    queryKey: ['media-encryption', 'assets', 'preview', assetIds, mode],
    queryFn: ({ signal }) => request<EncryptionEstimate>(selection + '/preview', { assetIds, mode }, signal),
    retry: false,
  });

export async function saveAssetEncryption(assetIds: string[], mode: EncryptionMode, immediate: boolean) {
  const saved = await request(selection + '/schedule', { assetIds, mode, immediate });
  await queryClient.invalidateQueries({ queryKey: ['media-encryption'] });
  return saved;
}
