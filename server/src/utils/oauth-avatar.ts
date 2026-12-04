import { lookup } from 'node:dns';
import { get } from 'node:https';
import { BlockList, isIP, type LookupFunction } from 'node:net';

// IANA special-purpose, local and multicast IPv4 networks.
const nonPublicIPv4 = new BlockList();
for (const [address, bits] of [
  ['0.0.0.0', 8],
  ['10.0.0.0', 8],
  ['100.64.0.0', 10],
  ['127.0.0.0', 8],
  ['169.254.0.0', 16],
  ['172.16.0.0', 12],
  ['192.0.0.0', 24],
  ['192.0.2.0', 24],
  ['192.88.99.0', 24],
  ['192.168.0.0', 16],
  ['198.18.0.0', 15],
  ['198.51.100.0', 24],
  ['203.0.113.0', 24],
  ['224.0.0.0', 3],
] as const) {
  nonPublicIPv4.addSubnet(address, bits);
}
const globalUnicast = new BlockList();
globalUnicast.addSubnet('2000::', 3, 'ipv6');
const nonPublicIPv6 = new BlockList();
for (const [address, bits] of [
  ['2001::', 23],
  ['2001:db8::', 32],
  ['2002::', 16],
  ['3fff::', 20],
] as const) {
  nonPublicIPv6.addSubnet(address, bits, 'ipv6');
}

const publicAddress = (address: string) => {
  const family = isIP(address);
  return family === 4
    ? !nonPublicIPv4.check(address)
    : family === 6 && globalUnicast.check(address, 'ipv6') && !nonPublicIPv6.check(address, 'ipv6');
};

const lookupAvatarHost: LookupFunction = (hostname, options, callback) => {
  lookup(hostname, { ...options, all: true }, (error, addresses) => {
    if (error || addresses.length === 0 || addresses.some(({ address }) => !publicAddress(address))) {
      callback(error ?? new Error('OAuth avatar host must resolve to public addresses'), '', 0);
      return;
    }
    const [first] = addresses;
    if (options.all) {
      callback(null, addresses);
    } else {
      callback(null, first.address, first.family);
    }
  });
};

// OAuth avatars are buffered for Sharp, so cap the download before decoding it.
const MAX_AVATAR_BYTES = 16 * 1024 * 1024;

export async function fetchOAuthAvatar(value: string, timeout: number): Promise<Buffer> {
  const url = new URL(value);
  const hostname = url.hostname.replace(/^\[|\]$/g, '');
  if (url.protocol !== 'https:' || url.username || url.password || (isIP(hostname) && !publicAddress(hostname))) {
    throw new Error('OAuth avatar requires a public HTTPS URL');
  }

  return new Promise((resolve, reject) => {
    const request = get(
      url,
      { agent: false, lookup: lookupAvatarHost, signal: AbortSignal.timeout(timeout) },
      (response) => {
        // Do not follow redirects. An avatar URL is the only authorized destination.
        if (response.statusCode !== 200 || !response.headers['content-type']?.startsWith('image/')) {
          response.destroy();
          reject(new Error('OAuth avatar response must be an image'));
          return;
        }

        const chunks: Buffer[] = [];
        let size = 0;
        response.on('data', (chunk: Buffer) => {
          size += chunk.length;
          if (size > MAX_AVATAR_BYTES) {
            response.destroy(new Error('OAuth avatar exceeds the image download limit'));
            return;
          }
          chunks.push(chunk);
        });
        response.once('error', reject);
        response.once('end', () => resolve(Buffer.concat(chunks, size)));
      },
    );
    request.once('error', reject);
  });
}
