import { BadRequestException, ServiceUnavailableException } from '@nestjs/common';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AssetMediaEncryptionController } from 'src/controllers/media-encryption.controller.js';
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
