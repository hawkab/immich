import { BadRequestException, ServiceUnavailableException } from '@nestjs/common';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  AssetMediaEncryptionController,
  MediaEncryptionController,
} from 'src/controllers/media-encryption.controller.js';
import type { AccessRepository } from 'src/repositories/access.repository.js';
import { AuthFactory } from 'test/factories/auth.factory.js';
import { newUuid } from 'test/small.factory.js';

const setup = (editable: Set<string>) => {
  vi.stubEnv('IMMICH_MEDIA_ENCRYPTION_SOCKET', '');
  const asset = {
    checkOwnerAccess: vi.fn().mockResolvedValue(new Set<string>()),
    checkPartnerEditAccess: vi.fn().mockResolvedValue(editable),
  };
  return { controller: new AssetMediaEncryptionController({ asset } as unknown as AccessRepository), asset };
};

afterEach(() => vi.unstubAllEnvs());

describe(AssetMediaEncryptionController.name, () => {
  it.each(['encrypted', 'plaintext', 'inherit'])('allows a partner editor to request %s', async (mode) => {
    const id = newUuid();
    const { controller, asset } = setup(new Set([id]));
    const auth = AuthFactory.create();
    await expect(controller.schedule(auth, { assetIds: [id], mode, immediate: true })).rejects.toBeInstanceOf(
      ServiceUnavailableException,
    );
    expect(asset.checkPartnerEditAccess).toHaveBeenCalledWith(auth.user.id, new Set([id]));
  });

  it('rejects view-only assets and rejects a mixed selection as a whole', async () => {
    const allowed = newUuid();
    const blocked = newUuid();
    const { controller } = setup(new Set([allowed]));
    const auth = AuthFactory.create();
    await expect(controller.status(auth, { assetIds: [blocked] })).rejects.toBeInstanceOf(BadRequestException);
    await expect(controller.preview(auth, { assetIds: [blocked], mode: 'plaintext' })).rejects.toBeInstanceOf(
      BadRequestException,
    );
    await expect(
      controller.schedule(auth, { assetIds: [allowed, blocked], mode: 'plaintext', immediate: true }),
    ).rejects.toBeInstanceOf(BadRequestException);
  });
});

describe(MediaEncryptionController.name, () => {
  it('only lists exceptions for media the caller can edit', async () => {
    const editable = { id: newUuid(), name: 'Editable.jpg' };
    const privateAsset = { id: newUuid(), name: 'Private.jpg' };
    const { asset } = setup(new Set([editable.id]));
    const dir = await mkdtemp(join(tmpdir(), 'immich-encryption-'));
    const socket = join(dir, 'control.sock');
    const server = createServer((_, response) => response.end(JSON.stringify([editable, privateAsset])));

    try {
      server.listen(socket);
      await once(server, 'listening');
      vi.stubEnv('IMMICH_MEDIA_ENCRYPTION_SOCKET', socket);
      const controller = new MediaEncryptionController({ asset } as unknown as AccessRepository);
      await expect(controller.exceptions(AuthFactory.create())).resolves.toEqual([editable]);
    } finally {
      server.close();
      await rm(dir, { recursive: true, force: true });
    }
  });
});
