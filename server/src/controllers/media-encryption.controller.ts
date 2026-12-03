import { BadRequestException, Body, Controller, Get, Post, ServiceUnavailableException } from '@nestjs/common';
import { ApiExcludeController } from '@nestjs/swagger';
import { request } from 'node:http';
import z from 'zod';
import type { AuthDto } from 'src/dtos/auth.dto.js';
import { Permission } from 'src/enum.js';
import { Auth, Authenticated } from 'src/middleware/auth.guard.js';
import { AccessRepository } from 'src/repositories/access.repository.js';
import { checkAccess, requireAccess } from 'src/utils/access.js';

const mediaEncryptionRule = z.strictObject({
  enabled: z.boolean(),
  all: z.boolean(),
  from: z.iso.date().nullable(),
  to: z.iso.date().nullable(),
  assetIds: z.array(z.uuid()),
  albumIds: z.array(z.uuid()),
});

function parse<T>(within: z.ZodType<T>, body: unknown): T {
  const result = within.safeParse(body);
  if (!result.success) {
    throw new BadRequestException(result.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`));
  }
  return result.data;
}

async function callControl<T = unknown>(path: string, method: 'GET' | 'POST', payload?: object): Promise<T> {
  const socketPath = process.env.IMMICH_MEDIA_ENCRYPTION_SOCKET;
  if (!socketPath) {
    throw new ServiceUnavailableException('Protected media storage is not initialized');
  }
  const body = payload ? JSON.stringify(payload) : undefined;
  return new Promise((resolve, reject) => {
    const unavailable = () => reject(new ServiceUnavailableException('Media encryption worker is unavailable'));
    const upstream = request(
      { socketPath, path, method, headers: body ? { 'Content-Length': Buffer.byteLength(body) } : undefined },
      (response) => {
        response.setEncoding('utf8');
        let output = '';
        response.on('data', (chunk: string) => (output += chunk));
        response.on('error', unavailable);
        response.on('end', () => {
          try {
            const value = JSON.parse(output);
            if (response.statusCode === 200) {
              resolve(value);
            } else if (response.statusCode === 400) {
              reject(new BadRequestException(value.error));
            } else {
              unavailable();
            }
          } catch {
            unavailable();
          }
        });
      },
    );
    upstream.on('error', unavailable);
    upstream.end(body);
  });
}

@ApiExcludeController()
@Controller('admin/media-encryption')
export class MediaEncryptionController {
  constructor(private access: AccessRepository) {}

  @Get()
  @Authenticated({ admin: true, permission: Permission.AdminConfigRead })
  status() {
    return callControl('/status', 'GET');
  }

  @Get('exceptions')
  @Authenticated({ admin: true, permission: Permission.AdminConfigRead })
  async exceptions(@Auth() auth: AuthDto) {
    const entries = await callControl<{ id: string; name: string; phase: string }[]>('/exceptions', 'GET');
    const visible = await checkAccess(this.access, {
      auth,
      permission: Permission.AssetEditGet,
      ids: entries.map(({ id }) => id),
    });
    return entries.filter(({ id }) => visible.has(id));
  }

  @Post('preview')
  @Authenticated({ admin: true, permission: Permission.AdminConfigRead })
  preview(@Body() rule: unknown) {
    return callControl('/preview', 'POST', parse(mediaEncryptionRule, rule));
  }

  @Post('schedule')
  @Authenticated({ admin: true, permission: Permission.AdminConfigUpdate })
  schedule(@Body() rule: unknown) {
    return callControl('/schedule', 'POST', parse(mediaEncryptionRule, rule));
  }

  @Post('apply')
  @Authenticated({ admin: true, permission: Permission.AdminConfigUpdate })
  apply(@Body() rule: unknown) {
    return callControl('/apply', 'POST', parse(mediaEncryptionRule, rule));
  }

  @Post('start')
  @Authenticated({ admin: true, permission: Permission.AdminConfigUpdate })
  start() {
    return callControl('/start', 'POST');
  }
}

const assetSelection = z.strictObject({ assetIds: z.array(z.uuid()).nonempty() });
const encryptionPreference = assetSelection.extend({ mode: z.enum(['encrypted', 'plaintext', 'inherit']) });
const schedulePreference = encryptionPreference.extend({ immediate: z.boolean() });

@ApiExcludeController()
@Controller('media-encryption/assets')
export class AssetMediaEncryptionController {
  constructor(private access: AccessRepository) {}

  @Post('status')
  @Authenticated({ permission: Permission.AssetEditGet })
  async status(@Auth() auth: AuthDto, @Body() body: unknown) {
    const selection = parse(assetSelection, body);
    await requireAccess(this.access, { auth, permission: Permission.AssetEditGet, ids: selection.assetIds });
    return callControl('/assets/status', 'POST', selection);
  }

  @Post('preview')
  @Authenticated({ permission: Permission.AssetEditCreate })
  async preview(@Auth() auth: AuthDto, @Body() body: unknown) {
    const selection = parse(encryptionPreference, body);
    await requireAccess(this.access, { auth, permission: Permission.AssetEditCreate, ids: selection.assetIds });
    return callControl('/assets/preview', 'POST', selection);
  }

  @Post('schedule')
  @Authenticated({ permission: Permission.AssetEditCreate })
  async schedule(@Auth() auth: AuthDto, @Body() body: unknown) {
    const selection = parse(schedulePreference, body);
    await requireAccess(this.access, { auth, permission: Permission.AssetEditCreate, ids: selection.assetIds });
    return callControl('/assets/schedule', 'POST', selection);
  }
}
