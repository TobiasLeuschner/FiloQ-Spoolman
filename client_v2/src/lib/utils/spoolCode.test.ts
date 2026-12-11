import { describe, expect, it } from 'vitest';
import { parseSpoolCode } from './spoolCode';

describe('parseSpoolCode', () => {
	it('reads the compact scheme for spools, filaments and locations', () => {
		expect(parseSpoolCode('WEB+SPOOLMAN:S-12')).toEqual({ kind: 'spool', id: 12 });
		expect(parseSpoolCode('web+spoolman:f-3')).toEqual({ kind: 'filament', id: 3 });
		expect(parseSpoolCode('WEB+SPOOLMAN:L-7')).toEqual({ kind: 'location', id: 7 });
	});

	it('reads the browser links, also under a base path', () => {
		expect(parseSpoolCode('https://host/spool/show/12')).toEqual({ kind: 'spool', id: 12 });
		expect(parseSpoolCode('http://host:7912/spoolman/location/show/7/')).toEqual({ kind: 'location', id: 7 });
	});

	it('ignores anything else', () => {
		expect(parseSpoolCode('WEB+SPOOLMAN:X-1')).toBeNull();
		expect(parseSpoolCode('https://host/location/show/Shelf')).toBeNull();
		expect(parseSpoolCode('hello')).toBeNull();
	});
});
