import { describe, expect, it } from 'vitest';
import en from '../../../locales/en/common.json';
import de from '../../../locales/de/common.json';
import { keyPart } from './messageKey';

const PLURAL = /_(zero|one|two|few|many|other)$/;

describe('keyPart', () => {
	it('turns snake_case into camelCase', () => {
		expect(keyPart('spool_low')).toBe('spoolLow');
		expect(keyPart('persistent_notification')).toBe('persistentNotification');
		expect(keyPart('consumed')).toBe('consumed');
	});
});

describe('locale keys', () => {
	// paraglide's i18next plugin reads `stem_word` as stem + context and merges keys that share
	// a stem into one message, so two such keys silently lose their own lookups.
	for (const [lang, messages] of [
		['en', en],
		['de', de]
	] as const) {
		it(`${lang}: no two keys collapse into one i18next context`, () => {
			const stems = new Map<string, string[]>();
			for (const key of Object.keys(messages)) {
				if (PLURAL.test(key)) continue;
				const last = key.slice(key.lastIndexOf('.') + 1);
				const i = last.lastIndexOf('_');
				if (i <= 0) continue;
				const stem = key.slice(0, key.length - last.length + i);
				stems.set(stem, [...(stems.get(stem) ?? []), key]);
			}
			const shared = [...stems.values()].filter((keys) => keys.length > 1);
			expect(shared).toEqual([]);
		});
	}
});
