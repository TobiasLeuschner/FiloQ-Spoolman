import { describe, expect, it } from 'vitest';
import { parseCountCode, RecentScans } from './input';

describe('parseCountCode', () => {
	it('reads Spoolman QR codes', () => {
		expect(parseCountCode('WEB+SPOOLMAN:S-12')).toEqual({ spool_id: 12 });
		expect(parseCountCode('https://spools.example/spool/show/7')).toEqual({ spool_id: 7 });
	});

	it('reads FiloQ app codes as the tag they are', () => {
		expect(parseCountCode('https://filoq.de/t/0011223344556677?v=1')).toEqual({
			tag_uid: '0011223344556677'
		});
	});

	it('ignores filament codes, which name no spool', () => {
		expect(parseCountCode('WEB+SPOOLMAN:F-3')).toBeNull();
	});

	it('reads bare and printed spool ids', () => {
		expect(parseCountCode(' 42 ')).toEqual({ spool_id: 42 });
		expect(parseCountCode('#42')).toEqual({ spool_id: 42 });
	});

	it('takes hex as a tag UID', () => {
		expect(parseCountCode('04:a2:b3:c4')).toEqual({ tag_uid: '04:a2:b3:c4' });
		expect(parseCountCode('04A2B3C4D5E6F7')).toEqual({ tag_uid: '04A2B3C4D5E6F7' });
		expect(parseCountCode('04112233')).toEqual({ tag_uid: '04112233' });
	});

	it('rejects anything else', () => {
		expect(parseCountCode('')).toBeNull();
		expect(parseCountCode('hello world')).toBeNull();
	});
});

describe('RecentScans', () => {
	it('lets a key through once per window', () => {
		const recent = new RecentScans(1000);
		expect(recent.fresh('s1', 0)).toBe(true);
		expect(recent.fresh('s1', 500)).toBe(false);
		expect(recent.fresh('s2', 500)).toBe(true);
		expect(recent.fresh('s1', 1600)).toBe(true);
	});
});
