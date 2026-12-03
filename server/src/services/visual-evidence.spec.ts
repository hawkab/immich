import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import sharp from 'sharp';
import { AssetFileType, AssetType } from 'src/enum.js';
import { SearchService } from 'src/services/search.service.js';
import { mediaProof } from 'src/utils/media-generation.js';
import { reviewedRegionMetadataKey } from 'src/utils/visual-evidence.js';
import { AssetFactory } from 'test/factories/asset.factory.js';
import { AuthFactory } from 'test/factories/auth.factory.js';
import { getForAsset } from 'test/mappers.js';
import { newUuid } from 'test/small.factory.js';
import { newTestService } from 'test/utils.js';

const setup = async () => {
  const { sut, mocks } = newTestService(SearchService);
  const auth = AuthFactory.create();
  const asset = AssetFactory.create({ ownerId: auth.user.id, type: AssetType.Video, duration: 2500 });
  mocks.asset.getById.mockResolvedValue(getForAsset(asset));
  mocks.access.asset.checkOwnerAccess.mockResolvedValue(new Set([asset.id]));
  mocks.machineLearning.encodeText.mockResolvedValue('[1,0]');
  mocks.machineLearning.encodeImageBuffer.mockResolvedValue('[1,0]');
  mocks.media.extractVideoFrame.mockResolvedValue(
    await sharp({ create: { width: 80, height: 40, channels: 3, background: 'red' } })
      .jpeg()
      .toBuffer(),
  );
  const dto = {
    assetId: asset.id,
    sourceChecksum: asset.checksum.toString('base64'),
    query: 'red',
    time: 1,
    localize: false,
  };
  return { sut, mocks, auth, asset, dto };
};

describe('visual evidence access and source binding', () => {
  it('uses the reviewed image bounds only when localization is requested for that generation and query', async () => {
    const { sut, mocks, auth, dto } = await setup();
    const folder = await mkdtemp(join(tmpdir(), 'immich-visual-review-'));
    try {
      const path = join(folder, 'preview.jpg');
      await writeFile(
        path,
        await sharp({ create: { width: 80, height: 40, channels: 3, background: 'red' } })
          .jpeg()
          .toBuffer(),
      );
      const asset = AssetFactory.from({ ownerId: auth.user.id, type: AssetType.Image })
        .file({ path, type: AssetFileType.Preview })
        .build();
      mocks.access.asset.checkOwnerAccess.mockResolvedValue(new Set([asset.id]));
      mocks.asset.getById.mockResolvedValue(getForAsset(asset));
      const proof = mediaProof({ ...asset, edits: [] });
      const region = { x: 0.6, y: 0.65, width: 0.25, height: 0.2 };
      mocks.asset.getMetadataByKey.mockResolvedValue({
        key: reviewedRegionMetadataKey,
        value: { generation: proof.generation, query: 'кошка', region },
        updatedAt: new Date(),
      });
      const request = {
        ...dto,
        assetId: asset.id,
        sourceChecksum: proof.sourceChecksum,
        query: ' КОШКА ',
        time: undefined,
      };
      const result = await sut.visualEvidence(auth, { ...request, localize: true });
      expect(result).toMatchObject({ similarity: 1, generation: proof.generation, localized: true, region });
      const unlocalized = await sut.visualEvidence(auth, request);
      expect(unlocalized).toMatchObject({ localized: false, region: { x: 0, y: 0, width: 1, height: 1 } });
      expect(mocks.asset.getMetadataByKey).toHaveBeenCalledWith(asset.id, reviewedRegionMetadataKey);
      expect(mocks.asset.getMetadataByKey).toHaveBeenCalledTimes(1);
      expect(mocks.machineLearning.encodeImageBuffer).toHaveBeenCalledTimes(1);
    } finally {
      await rm(folder, { recursive: true, force: true });
    }
  });

  it('extracts an actual frame at the returned playback time and caches the calculation', async () => {
    const { sut, mocks, auth, asset, dto } = await setup();
    const result = await sut.visualEvidence(auth, dto);
    expect(result).toMatchObject({
      assetId: asset.id,
      sourceChecksum: dto.sourceChecksum,
      time: 1,
      similarity: 1,
      localized: false,
    });
    expect(mocks.media.extractVideoFrame).toHaveBeenCalledWith(asset.originalPath, 1);
    await sut.visualEvidence(auth, dto);
    expect(mocks.media.extractVideoFrame).toHaveBeenCalledTimes(1);
    mocks.access.asset.checkOwnerAccess.mockResolvedValue(new Set());
    await expect(sut.visualEvidence(auth, dto)).rejects.toThrow('access');
  });
  it('refuses stale media and out-of-duration timestamps before inference', async () => {
    const { sut, mocks, auth, dto } = await setup();
    await expect(sut.visualEvidence(auth, { ...dto, sourceChecksum: 'changed' })).rejects.toThrow('changed');
    await expect(sut.visualEvidence(auth, { ...dto, time: 3 })).rejects.toThrow('unavailable');
    expect(mocks.machineLearning.encodeImageBuffer).not.toHaveBeenCalled();
  });
  it('rechecks access after inference and checks the reference asset independently', async () => {
    const { sut, mocks, auth, asset, dto } = await setup();
    mocks.access.asset.checkOwnerAccess.mockResolvedValueOnce(new Set([asset.id])).mockResolvedValue(new Set());
    await expect(sut.visualEvidence(auth, dto)).rejects.toThrow('access');
    mocks.access.asset.checkOwnerAccess.mockResolvedValue(new Set([asset.id]));
    await expect(sut.visualEvidence(auth, { ...dto, query: undefined, queryAssetId: newUuid() })).rejects.toThrow(
      'access',
    );
  });
});
