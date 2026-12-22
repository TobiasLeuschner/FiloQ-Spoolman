<script lang="ts">
	import Toggle from '$components/Toggle.svelte';
	import Card from '$components/Card.svelte';
	import SettingRow from '$components/settings/SettingRow.svelte';
	import ExtraFieldsManager from '$components/settings/ExtraFieldsManager.svelte';
	import ExtraFieldLinks from '$components/settings/ExtraFieldLinks.svelte';
	import ScannerSettings from '$components/settings/ScannerSettings.svelte';
	import ArrowRight from '@lucide/svelte/icons/arrow-right';
	import { settings } from '$lib/stores/settings.svelte';
	import { theme, type ThemePref } from '$lib/stores/theme.svelte';
	import { locales, getLocale, setLocale, isLocale } from '$lib/paraglide/runtime.js';
	import * as m from '$lib/paraglide/messages';
	import { auth } from '$lib/stores/auth.svelte';
	import { languages } from '$lib/i18n/languages';
	import { trackSave } from '$lib/utils/autosave';
	import { numericInput, parseDecimal } from '$lib/utils/numeric';
	import { page } from '$app/state';
	import { entityFromUrl, gotoEntity, EXTRA_FIELDS_ANCHOR } from '$lib/settings/params';
	import { resolve } from '$app/paths';

	// Which entity's extra fields to show comes from the URL (`?fields=…`), so the
	// inspectors can link straight at the tab they're about; a URL that says nothing
	// falls back to spools.
	let fieldsEntity = $derived(entityFromUrl(page.url.searchParams) ?? 'spool');

	// Setting a reader up is a hardware topic — which board, which firmware, how it
	// reaches an instance behind a reverse proxy — so it lives in the wiki, where it
	// can be corrected and extended without a release.
	const SCANNER_WIKI_URL = 'https://github.com/Donkie/Spoolman/wiki/Tag-scanners';

	const themeOptions: { value: ThemePref; label: () => string }[] = [
		{ value: 'system', label: m['settings.appearance.theme.system'] },
		{ value: 'light', label: m['settings.appearance.theme.light'] },
		{ value: 'dark', label: m['settings.appearance.theme.dark'] }
	];

	function saveCurrency(v: string) {
		const code = v.trim().toUpperCase();
		if (/^[A-Z]{3}$/.test(code)) trackSave(settings.setCurrency(code));
	}
	function saveBaseUrl(v: string) {
		trackSave(settings.setBaseUrl(v.trim()));
	}

	// The threshold box takes either decimal separator (see $lib/utils/numeric.ts).
	// What was typed stays on screen for as long as the stored number is still the
	// one it produced, so storing the canonical 1.5 doesn't rewrite a typed "1,5"
	// mid-keystroke — and an emptied box doesn't immediately refill itself with the
	// 0 it stores, which would leave the next digits typed after a stray zero.
	let thresholdDraft = $state<string | null>(null);
	let thresholdStored = $state(0);
	let thresholdText = $derived(
		thresholdDraft !== null && thresholdStored === settings.lowThreshold
			? thresholdDraft
			: String(settings.lowThreshold)
	);
	function saveThreshold(v: string) {
		thresholdDraft = v;
		thresholdStored = parseDecimal(v) ?? 0;
		settings.setLowThreshold(thresholdStored);
	}

	function saveArchiveBelow(input: HTMLInputElement) {
		const grams = Math.max(0, parseDecimal(input.value) ?? 0);
		input.value = String(grams);
		if (grams !== settings.autoArchiveBelow) trackSave(settings.setAutoArchiveBelow(grams));
	}

	let localeData = locales.map((code) => {
		return {
			code,
			langData: languages[code]
		};
	});
</script>

<svelte:head>
	<title>{m['documentTitle.settings.list']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<div class="title">{m['settings.header']()}</div>

		{#if !auth.canManage}
			<p class="notice">{m['auth.readOnlyNotice']()}</p>
		{/if}

		<!-- Every control below writes through POST /setting/{key}, which the server
		     gates at manage. `inert` removes the whole subtree from interaction and from
		     the accessibility tree with one attribute, which beats threading a `disabled`
		     prop through a dozen components that were never built to take one. This is
		     cosmetic; the server is the authority. -->
		<div class="sections" inert={!auth.canManage}>
			<div class="sec-label">{m['settings.appearance.tab']()}</div>
			<Card divided>
				<SettingRow
					title={m['settings.appearance.theme.label']()}
					desc={m['settings.appearance.theme.desc']()}
				>
					<div class="seg" role="group" aria-label={m['settings.appearance.theme.label']()}>
						{#each themeOptions as opt (opt.value)}
							<button
								type="button"
								class="seg-btn"
								class:active={theme.pref === opt.value}
								aria-pressed={theme.pref === opt.value}
								onclick={() => theme.setPref(opt.value)}
							>
								{opt.label()}
							</button>
						{/each}
					</div>
				</SettingRow>
				<SettingRow title={m['settings.language.label']()} desc={m['settings.language.desc']()}>
					<select
						class="lang"
						aria-label={m['settings.language.label']()}
						value={getLocale()}
						onchange={(e) => {
							if (isLocale(e.currentTarget.value)) setLocale(e.currentTarget.value);
						}}
					>
						{#each localeData as locale (locale.code)}
							<option value={locale.code}>{locale.langData.name}</option>
						{/each}
					</select>
				</SettingRow>
			</Card>

			<div class="sec-label">{m['settings.general.tab']()}</div>
			<Card divided>
				<SettingRow
					title={m['settings.general.currency.label']()}
					desc={m['settings.general.currency.desc']()}
				>
					<input
						class="code mono"
						aria-label={m['settings.general.currency.label']()}
						value={settings.currency}
						maxlength="3"
						onchange={(e) => saveCurrency(e.currentTarget.value)}
					/>
				</SettingRow>
				<SettingRow
					title={m['settings.general.roundPrices.label']()}
					desc={m['settings.general.roundPrices.tooltip']()}
				>
					<Toggle
						checked={settings.roundPrices}
						onchange={(v) => trackSave(settings.setRoundPrices(v))}
						ariaLabel={m['settings.general.roundPrices.label']()}
					/>
				</SettingRow>
				<SettingRow
					title={m['settings.general.baseUrl.label']()}
					desc={m['settings.general.baseUrl.tooltip']()}
				>
					<input
						class="url"
						aria-label={m['settings.general.baseUrl.label']()}
						value={settings.baseUrl}
						placeholder="https://spoolman.example.com"
						onchange={(e) => saveBaseUrl(e.currentTarget.value)}
					/>
				</SettingRow>
			</Card>

			<div class="sec-label">{m['settings.library.tab']()}</div>
			<Card divided>
				<SettingRow
					title={m['settings.library.lowThreshold.label']()}
					desc={m['settings.library.lowThreshold.desc']()}
				>
					<input
						class="num mono"
						type="text"
						inputmode="decimal"
						use:numericInput={{ negative: false }}
						aria-label={m['settings.library.lowThreshold.label']()}
						value={thresholdText}
						oninput={(e) => saveThreshold(e.currentTarget.value)}
					/>
					<span class="unit">g</span>
				</SettingRow>
				<SettingRow
					title={m['settings.library.autoArchive.label']()}
					desc={m['settings.library.autoArchive.desc']()}
				>
					<Toggle
						checked={settings.autoArchiveEmpty}
						onchange={(v) => trackSave(settings.setAutoArchiveEmpty(v))}
						ariaLabel={m['settings.library.autoArchive.label']()}
					/>
				</SettingRow>
				<SettingRow
					title={m['settings.library.autoArchiveBelow.label']()}
					desc={m['settings.library.autoArchiveBelow.desc']()}
				>
					<input
						class="num mono"
						type="text"
						inputmode="decimal"
						use:numericInput={{ negative: false }}
						aria-label={m['settings.library.autoArchiveBelow.label']()}
						value={String(settings.autoArchiveBelow)}
						disabled={!settings.autoArchiveEmpty}
						onchange={(e) => saveArchiveBelow(e.currentTarget)}
					/>
					<span class="unit">g</span>
				</SettingRow>
			</Card>

			<div class="sec-label">{m['settings.scanner.tab']()}</div>
			<div class="subtitle sub2">
				<!-- How a reader reaches Spoolman is a topic, not a caption: it needs
				     wiring diagrams and firmware, which belong in the wiki rather than in
				     a paragraph nobody reads twice. -->
				<a class="doclink" href={SCANNER_WIKI_URL} target="_blank" rel="noopener noreferrer">
					{m['settings.scanner.docs']()}
					<ArrowRight size={13} />
				</a>
			</div>
			<ScannerSettings />

			<div class="sec-label" id={EXTRA_FIELDS_ANCHOR}>{m['settings.extraFields.tab']()}</div>
			<div class="subtitle sub2">
				<p>{m['settings.extraFields.description.intro']()}</p>
				<p>{m['settings.extraFields.description.constraints']()}</p>
				<p>{m['settings.extraFields.description.keyUsage']()}</p>
				<p>{m['settings.extraFields.description.tableViews']()}</p>
			</div>
			<ExtraFieldsManager entity={fieldsEntity} onentity={gotoEntity} />

			<div class="sec-label">{m['settings.fieldLinks.tab']()}</div>
			<div class="subtitle sub2">
				<p>{m['settings.fieldLinks.intro']()}</p>
				<p>{m['settings.fieldLinks.types']()}</p>
			</div>
			<ExtraFieldLinks entity={fieldsEntity} />

			<!-- Administrators only: a migration replaces settings and fills every table. -->
			{#if !auth.enabled || auth.isAdmin}
				<div class="sec-label">{m['settings.migrate.tab']()}</div>
				<div class="subtitle sub2">{m['settings.migrate.desc']()}</div>
				<Card>
					<a class="migrate-link" href={resolve('/migrate')}>
						{m['settings.migrate.link']()}
						<ArrowRight size={14} />
					</a>
				</Card>
			{/if}
		</div>

		<!-- Outside the inert block: bulk edits and exports are open to the edit level, and the
		     pages say themselves which parts need more. -->
		{#if auth.canEdit || !auth.enabled}
			<div class="sec-label">{m['settings.data.tab']()}</div>
			<div class="subtitle sub2">{m['settings.data.desc']()}</div>
			<Card divided>
				<a class="migrate-link" href={resolve('/data')}>
					{m['settings.data.link']()}
					<ArrowRight size={14} />
				</a>
				{#if !auth.enabled || auth.isAdmin}
					<a class="migrate-link" href={resolve('/backups')}>
						{m['settings.data.backups']()}
						<ArrowRight size={14} />
					</a>
				{/if}
			</Card>
		{/if}
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-height: 0;
		padding: 22px 24px 48px;
	}
	.wrap {
		max-width: 680px;
		margin: 0 auto;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
	}
	.subtitle {
		font-size: 12px;
		color: var(--text-dim);
		margin-top: 3px;
	}
	.sub2 {
		margin-bottom: 10px;
		line-height: 1.5;
	}
	.doclink {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		color: var(--accent-link);
		text-decoration: none;
	}
	.migrate-link {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 12px 14px;
		color: var(--text);
		text-decoration: none;
	}
	.migrate-link:hover {
		color: var(--accent);
	}
	.doclink:hover {
		text-decoration: underline;
	}
	.sec-label {
		font-size: 11px;
		text-transform: uppercase;
		letter-spacing: 0.07em;
		color: var(--text-dim);
		padding: 22px 0 8px;
		/* Deep links (#extra-fields) scroll a section to the top of the page's own
		   scroller; leave it some air rather than jamming it against the edge. */
		scroll-margin-top: 16px;
	}
	.code,
	.url,
	.num,
	.lang {
		background: var(--input-bg);
		border: 1px solid var(--border-input);
		border-radius: var(--radius);
		color: var(--text);
		padding: 6px 10px;
		font-size: 12.5px;
	}
	.lang {
		min-width: 160px;
	}
	.code {
		width: 70px;
		text-align: center;
		text-transform: uppercase;
	}
	.url {
		width: 260px;
		max-width: 45vw;
	}
	.num {
		width: 70px;
		text-align: right;
	}
	.unit {
		font-size: 12px;
		color: var(--text-dim);
	}
	.seg {
		display: inline-flex;
		gap: 2px;
		padding: 2px;
		background: var(--input-bg);
		border: 1px solid var(--border-input);
		border-radius: var(--radius);
	}
	.seg-btn {
		background: none;
		border: none;
		color: var(--text-muted);
		padding: 5px 12px;
		font-size: 12.5px;
		font-weight: 500;
		border-radius: var(--radius-sm);
		cursor: pointer;
	}
	.seg-btn:hover {
		color: var(--text-2);
	}
	.seg-btn.active {
		background: var(--accent-fill);
		color: #fff;
	}

	/* iOS browsers zoom the page when a field under 16px is focused. Only on touch devices
	   running iOS: -webkit-touch-callout is supported by iOS WebKit alone. */
	@media (pointer: coarse) {
		@supports (-webkit-touch-callout: none) {
			.code,
			.url,
			.num,
			.lang {
				font-size: 16px;
			}
		}
	}

	.notice {
		margin: 0 0 12px;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
		background: var(--surface-sunken);
		color: var(--text-2);
		font-size: 0.82rem;
	}
</style>
