import { BadRequestException, Body, Controller, Get, Post, ServiceUnavailableException } from '@nestjs/common';
import { ApiExcludeController } from '@nestjs/swagger';
import { request } from 'node:http';
import z from 'zod';
import { Permission } from 'src/enum.js';
import { Authenticated } from 'src/middleware/auth.guard.js';

const mediaEncryptionRule = z.strictObject({
  enabled: z.boolean(),
  all: z.boolean(),
  from: z.iso.date().nullable(),
  to: z.iso.date().nullable(),
  assetIds: z.array(z.uuid()),
  albumIds: z.array(z.uuid()),
});

type Rule = z.infer<typeof mediaEncryptionRule>;

function parseRule(body: unknown): Rule {
  const result = mediaEncryptionRule.safeParse(body);
  if (!result.success) {
    throw new BadRequestException(result.error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`));
  }
  return result.data;
}

async function callControl(path: string, method: 'GET' | 'POST', rule?: Rule): Promise<unknown> {
  const socketPath = process.env.IMMICH_MEDIA_ENCRYPTION_SOCKET;
  if (!socketPath) {
    throw new ServiceUnavailableException('Protected media storage is not initialized');
  }
  const body = rule ? JSON.stringify(rule) : undefined;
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
  @Get()
  @Authenticated({ admin: true, permission: Permission.AdminConfigRead })
  status() {
    return callControl('/status', 'GET');
  }

  @Post('preview')
  @Authenticated({ admin: true, permission: Permission.AdminConfigRead })
  preview(@Body() rule: unknown) {
    return callControl('/preview', 'POST', parseRule(rule));
  }

  @Post('schedule')
  @Authenticated({ admin: true, permission: Permission.AdminConfigUpdate })
  schedule(@Body() rule: unknown) {
    return callControl('/schedule', 'POST', parseRule(rule));
  }

  @Post('start')
  @Authenticated({ admin: true, permission: Permission.AdminConfigUpdate })
  start() {
    return callControl('/start', 'POST');
  }
}
