import { describe, expect, it, vi } from 'vitest';
import type { Spool, Tag } from '$lib/types';
import {
	APP_LINK_PLACEHOLDER,
	appLinkUrl,
	ensureQrCodes,
	newQrCode,
	parseAppLink,
	QR_TAG_FORMAT,
	spoolQrCode
} from './appLink';
import { qrContent, qrTemplate } from './qr';
import type { QrElement } from './types';
import type { LabelBinding } from './template';

const tag = (uid: string, format?: string): Tag => ({ uid, format, added: '2026-01-01T00:00:00Z' });
const spool = (id: number, tags: Tag[] = []) => ({ id, tags }) as unknown as Spool;
const appQr: QrElement = { id: 'q', type: 'qr', x: 0, y: 0, size: 10, ec: 'H', encoding: 'app', logo: false };

describe('FiloQ app links', () => {
	it('builds and reads the link the FiloQ app prints and opens', () => {
		const code = newQrCode();
		expect(code).toMatch(/^[0-9A-F]{16}$/);
		expect(newQrCode()).not.toBe(code);
		expect(appLinkUrl(code)).toBe(`https://filoq.de/t/${code}?v=1`);
		expect(parseAppLink(appLinkUrl(code))).toBe(code);
	});

	it('reads NFC tag links with separators and any newer version', () => {
		expect(parseAppLink('https://filoq.de/t/04:a1:b2:c3')).toBe('04A1B2C3');
		expect(parseAppLink(' https://FILOQ.de/t/0011223344556677?v=3 ')).toBe('0011223344556677');
	});

	it('ignores everything else', () => {
		for (const raw of [
			'WEB+SPOOLMAN:S-1',
			'https://example.com/t/04A1B2C3',
			'https://filoq.de/x/04A1B2C3',
			'https://filoq.de/t/04A1B2',
			'https://filoq.de/t/zzzzzzzz',
			'https://filoq.de/t/04A1B2C3?v=0',
			'not a url'
		]) {
			expect(parseAppLink(raw), raw).toBeNull();
		}
	});

	it('finds the QR code among a spool\u2019s NFC tags', () => {
		expect(spoolQrCode([tag('04A1B2C3', 'ntag'), tag('0011223344556677', QR_TAG_FORMAT)])).toBe(
			'0011223344556677'
		);
		expect(spoolQrCode([tag('04A1B2C3')])).toBeUndefined();
	});
});

describe('ensureQrCodes', () => {
	it('keeps existing codes and links new ones only where missing', async () => {
		const link = vi.fn(async (_id: number, code: string) => tag(code, QR_TAG_FORMAT));
		const { spools, failed } = await ensureQrCodes(
			[spool(1, [tag('0011223344556677', QR_TAG_FORMAT)]), spool(2, [tag('04A1B2C3')])],
			link
		);
		expect(failed).toBe(0);
		expect(link).toHaveBeenCalledOnce();
		expect(link.mock.calls[0][0]).toBe(2);
		expect(spoolQrCode(spools[0].tags)).toBe('0011223344556677');
		expect(spoolQrCode(spools[1].tags)).toBe(link.mock.calls[0][1]);
	});

	it('counts spools whose code cannot be linked and leaves them as they were', async () => {
		vi.spyOn(console, 'error').mockImplementation(() => {});
		const { spools, failed } = await ensureQrCodes([spool(1), spool(2)], async (id, code) => {
			if (id === 1) throw new Error('offline');
			return tag(code, QR_TAG_FORMAT);
		});
		expect(failed).toBe(1);
		expect(spools[0].tags).toEqual([]);
		expect(spoolQrCode(spools[1].tags)).toBeDefined();
	});
});

describe('qrContent with the FiloQ app encoding', () => {
	const ctx = { baseUrl: 'https://spools.example' };

	it('encodes the spool\u2019s own code', () => {
		const binding = { spool: spool(7, [tag('0011223344556677', QR_TAG_FORMAT)]) } as unknown as LabelBinding;
		expect(qrContent(appQr, 7, ctx, binding)).toBe('https://filoq.de/t/0011223344556677?v=1');
	});

	it('falls back to the compact code without one, and for other label kinds', () => {
		expect(qrContent(appQr, 7, ctx, { spool: spool(7) } as unknown as LabelBinding)).toBe('WEB+SPOOLMAN:S-7');
		expect(qrContent(appQr, 3, { ...ctx, kind: 'filament' })).toBe('WEB+SPOOLMAN:F-3');
		expect(qrContent(appQr, 5, { ...ctx, kind: 'location' })).toBe('WEB+SPOOLMAN:L-5');
	});

	it('previews a link of the real length', () => {
		expect(qrTemplate(appQr, ctx)).toBe(APP_LINK_PLACEHOLDER);
		expect(APP_LINK_PLACEHOLDER.length).toBe(appLinkUrl(newQrCode()).length);
	});
});
