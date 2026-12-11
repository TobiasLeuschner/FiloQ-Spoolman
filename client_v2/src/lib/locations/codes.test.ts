import { beforeEach, describe, expect, it, vi } from 'vitest';

// The FiloQ app's location codes, read in the web UI: name-based codes, codes
// the app assigned (field `filoq_codes`) and FiloQ Spoolman's id labels.

const server = vi.hoisted(() => ({
	fields: [] as { key: string }[],
	extra: {} as Record<string, Record<string, string>>,
	ids: {} as Record<number, string>
}));

vi.mock('$lib/api/fields', () => ({ getFields: async () => server.fields }));
vi.mock('$lib/api/http', () => ({
	HttpError: class HttpError extends Error {
		constructor(
			message: string,
			readonly status: number
		) {
			super(message);
		}
	},
	// /location?extra.filoq_codes=<term>: substring match, case-insensitive.
	getJson: async (_path: string, params: Record<string, string>) => {
		const term = Object.values(params)[0].toLowerCase();
		return Object.keys(server.extra).filter((n) =>
			(server.extra[n].filoq_codes ?? '').toLowerCase().includes(term)
		);
	}
}));
vi.mock('$lib/api/locations', async () => {
	const { HttpError } = await import('$lib/api/http');
	return {
		getLocationExtra: async (name: string) => server.extra[name] ?? {},
		getLocationById: async (id: number) => {
			if (!(id in server.ids)) throw new HttpError('404', 404);
			return { id, name: server.ids[id] };
		}
	};
});

const codes = (...keys: string[]) => JSON.stringify(keys.join('\n'));

beforeEach(() => {
	vi.resetModules();
	server.fields = [{ key: 'filoq_codes' }];
	server.extra = {};
	server.ids = { 6: 'Shelf A' };
});

describe('parseFiloqLocationCode', () => {
	it('reads the name, encoded or not, and nothing else', async () => {
		const { parseFiloqLocationCode } = await import('./codes');
		expect(parseFiloqLocationCode('FILOQ:L-Regal%20%C3%9C%20%2F%20oben')).toBe('Regal Ü / oben');
		expect(parseFiloqLocationCode('filoq:l-Shelf')).toBe('Shelf');
		expect(parseFiloqLocationCode('FILOQ:L-%E0')).toBeNull();
		expect(parseFiloqLocationCode('FILOQ:L-')).toBeNull();
		expect(parseFiloqLocationCode('WEB+SPOOLMAN:L-6')).toBeNull();
	});
});

describe('resolveLocationCode', () => {
	it('opens the location of the app code, the id label and an assigned code', async () => {
		server.extra = { 'Dry box': { filoq_codes: codes('qr:SHELF, 7', 'nfc:04A1') } };
		const { resolveLocationCode } = await import('./codes');
		expect(await resolveLocationCode('FILOQ:L-Dry%20box')).toBe('Dry box');
		expect(await resolveLocationCode('WEB+SPOOLMAN:L-6')).toBe('Shelf A');
		expect(await resolveLocationCode('http://pi/location/show/6')).toBe('Shelf A');
		expect(await resolveLocationCode(' SHELF, 7 ')).toBe('Dry box');
	});

	it('lets an assigned code win over the location inside the code', async () => {
		server.extra = { 'Box 2': { filoq_codes: codes('qr:FILOQ:L-Box%201') } };
		const { resolveLocationCode } = await import('./codes');
		expect(await resolveLocationCode('FILOQ:L-Box%201')).toBe('Box 2');
	});

	it('finds nothing for other codes, gone locations and similar codes', async () => {
		server.extra = { 'Dry box': { filoq_codes: codes('qr:ABC-123') } };
		const { resolveLocationCode } = await import('./codes');
		expect(await resolveLocationCode('ABC-12')).toBeNull();
		expect(await resolveLocationCode('WEB+SPOOLMAN:L-99')).toBeNull();
		expect(await resolveLocationCode('WEB+SPOOLMAN:S-6')).toBeNull();
	});

	it('does not search without the field, where the filter would match everything', async () => {
		server.fields = [];
		server.extra = { 'Dry box': { filoq_codes: codes('qr:XYZ') } };
		const { resolveLocationCode } = await import('./codes');
		expect(await resolveLocationCode('XYZ')).toBeNull();
	});
});

describe('findAssignedLocation for tags', () => {
	it('matches a tag UID whatever its case and separators', async () => {
		server.extra = { 'Dry box': { filoq_codes: codes('nfc:04A1B2C3') } };
		const { findAssignedLocation, tagKey } = await import('./codes');
		expect(await findAssignedLocation(tagKey('04:a1:b2:c3'))).toBe('Dry box');
		expect(await findAssignedLocation(tagKey('04A1'))).toBeNull();
	});
});
