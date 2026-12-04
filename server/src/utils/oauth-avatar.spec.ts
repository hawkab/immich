import { lookup, type LookupAddress, type LookupAllOptions } from 'node:dns';
import { EventEmitter } from 'node:events';
import type { ClientRequest, IncomingMessage } from 'node:http';
import { get, type RequestOptions } from 'node:https';
import { PassThrough } from 'node:stream';
import { fetchOAuthAvatar } from 'src/utils/oauth-avatar.js';

vi.mock('node:dns', () => ({ lookup: vi.fn() }));
vi.mock('node:https', () => ({ get: vi.fn() }));

const resolveHost = vi.mocked(
  lookup as (
    host: string,
    options: LookupAllOptions,
    callback: (error: NodeJS.ErrnoException | null, addresses: LookupAddress[]) => void,
  ) => void,
);
const requestAvatar = vi.mocked(
  get as (url: URL, options: RequestOptions, callback: (response: IncomingMessage) => void) => ClientRequest,
);

describe('fetchOAuthAvatar', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it.each(['http://avatar.example/image', 'https://[::1]/image', 'https://10.0.0.8/avatar', 'https://user@a.example/'])(
    'rejects a nonpublic or untrusted URL before opening a socket',
    async (url) => {
      await expect(fetchOAuthAvatar(url, 1000)).rejects.toThrow('public HTTPS URL');
      expect(get).not.toHaveBeenCalled();
    },
  );

  it('refuses DNS results that include a nonpublic address at connection time', async () => {
    resolveHost.mockImplementation((host, options, callback) => {
      expect(host).toBe('avatar.example');
      expect(options).toMatchObject({ all: true });
      callback(null, [{ address: 'fd00::1', family: 6 }]);
    });
    requestAvatar.mockImplementation((_url, options) => {
      const request = new EventEmitter();
      queueMicrotask(() => options.lookup?.('avatar.example', { all: true }, (error) => request.emit('error', error)));
      return request as ClientRequest;
    });
    await expect(fetchOAuthAvatar('https://avatar.example/image', 1000)).rejects.toThrow('public addresses');
  });

  it.each([200, 302])('returns an image only for a successful direct response (%s)', async (statusCode) => {
    requestAvatar.mockImplementation((_url, _options, callback) => {
      const response = Object.assign(new PassThrough(), {
        statusCode,
        headers: { 'content-type': 'image/png', location: '/other' },
      });
      callback(response as unknown as IncomingMessage);
      response.end(Buffer.from('image bytes'));
      return new EventEmitter() as ClientRequest;
    });
    const result = fetchOAuthAvatar('https://avatar.example/image', 1000);
    if (statusCode === 200) {
      await expect(result).resolves.toEqual(Buffer.from('image bytes'));
    } else {
      await expect(result).rejects.toThrow('response must be an image');
    }
    expect(get).toHaveBeenCalledOnce();
  });
});
