import { describe, expect, it } from 'vitest';
import { exportUrl } from './dataTransfer';

describe('exportUrl', () => {
	it('asks for CSV, which the server requires', () => {
		const url = new URL(exportUrl('spools', { delimiter: 'semicolon' }), 'http://x');
		expect(url.pathname).toMatch(/\/export\/spools$/);
		expect(url.searchParams.get('fmt')).toBe('csv');
		expect(url.searchParams.get('delimiter')).toBe('semicolon');
	});

	it('leaves out empty parameters', () => {
		const url = new URL(exportUrl('filaments', { bom: undefined, location: '' }), 'http://x');
		expect([...url.searchParams.keys()]).toEqual(['fmt']);
	});
});
