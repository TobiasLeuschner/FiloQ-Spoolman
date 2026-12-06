<script lang="ts">
	import Card from '$components/Card.svelte';
	import Button from '$components/Button.svelte';
	import PasswordInput from '$components/auth/PasswordInput.svelte';
	import { auth } from '$lib/stores/auth.svelte';
	import { HttpError, postJson } from '$lib/api/http';
	import { resolve } from '$app/paths';
	import * as m from '$lib/paraglide/messages';
	import ArrowRight from '@lucide/svelte/icons/arrow-right';
	import CheckCircle from '@lucide/svelte/icons/circle-check';
	import TriangleAlert from '@lucide/svelte/icons/triangle-alert';

	// Moving from another Spoolman instance into this one. The server does the work —
	// it fetches the source itself, so the source needs no CORS setup and nothing passes
	// through the browser — and this page walks through it: where from, what would come
	// over, then the import itself.

	interface Counts {
		vendors: number;
		filaments: number;
		spools: number;
		archived_spools: number;
		tags: number;
		locations: number;
		settings: number;
		extra_fields: number;
	}
	interface Preview {
		source_url: string;
		source_version: string;
		counts: Counts;
		target_empty: boolean;
		target_counts: { vendors: number; filaments: number; spools: number };
	}
	interface Result {
		source_version: string;
		counts: Counts;
	}

	let url = $state('');
	let apiKey = $state('');
	let needsKey = $state(false);
	let busy = $state(false);
	let error = $state('');
	let preview = $state<Preview | null>(null);
	let result = $state<Result | null>(null);

	let allowed = $derived(auth.canManage && (!auth.enabled || auth.isAdmin));

	function source() {
		return { url: url.trim(), api_key: needsKey && apiKey.trim() ? apiKey.trim() : null };
	}

	function describe(e: unknown): string {
		if (e instanceof HttpError) {
			const code = typeof e.body?.code === 'string' ? e.body.code : '';
			const message = typeof e.body?.message === 'string' ? e.body.message : '';
			switch (code) {
				case 'invalid_url':
					return m['migrate.error.invalidUrl']();
				case 'unreachable':
					return m['migrate.error.unreachable']({ detail: message });
				case 'unauthorized':
					needsKey = true;
					return m['migrate.error.unauthorized']();
				case 'not_spoolman':
					return m['migrate.error.notSpoolman']();
				case 'target_not_empty':
					return m['migrate.error.notEmpty']();
				case 'import_failed':
					return m['migrate.error.importFailed']({ detail: message });
			}
			if (message) return message;
		}
		return m['migrate.error.generic']();
	}

	async function check() {
		if (!url.trim()) {
			error = m['migrate.error.invalidUrl']();
			return;
		}
		busy = true;
		error = '';
		preview = null;
		try {
			preview = await postJson<Preview>('/migration/preview', source());
		} catch (e) {
			error = describe(e);
		} finally {
			busy = false;
		}
	}

	async function run() {
		busy = true;
		error = '';
		try {
			result = await postJson<Result>('/migration/run', source());
		} catch (e) {
			error = describe(e);
		} finally {
			busy = false;
		}
	}

	function rows(c: Counts): [string, number][] {
		return [
			[m['migrate.count.vendors'](), c.vendors],
			[m['migrate.count.filaments'](), c.filaments],
			[m['migrate.count.spools'](), c.spools],
			[m['migrate.count.archived'](), c.archived_spools],
			[m['migrate.count.tags'](), c.tags],
			[m['migrate.count.extraFields'](), c.extra_fields],
			[m['migrate.count.locations'](), c.locations],
			[m['migrate.count.settings'](), c.settings]
		];
	}
</script>

<svelte:head>
	<title>{m['documentTitle.migrate']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<div class="title">{m['migrate.header']()}</div>
		<p class="desc">{m['migrate.intro']()}</p>

		{#if !allowed}
			<p class="notice">{m['auth.forbidden']()}</p>
		{:else if result}
			<Card>
				<div class="pad done" role="status">
					<div class="headline"><CheckCircle size={18} /> {m['migrate.done']()}</div>
					<dl class="counts">
						{#each rows(result.counts) as [label, n] (label)}
							<dt>{label}</dt>
							<dd>{n}</dd>
						{/each}
					</dl>
					<p class="desc">{m['migrate.doneHint']()}</p>
					<div class="actions">
						<!-- A full load rather than a client-side navigation: every cache and
						     the settings store were filled from the empty instance. -->
						<Button
							href={resolve('/')}
							onclick={(e) => {
								e.preventDefault();
								window.location.href = resolve('/');
							}}
						>
							{m['migrate.toLibrary']()}
							<ArrowRight size={14} />
						</Button>
					</div>
				</div>
			</Card>
		{:else}
			<div class="sec-label">{m['migrate.step.source']()}</div>
			<Card>
				<form
					class="form"
					onsubmit={(e) => {
						e.preventDefault();
						check();
					}}
				>
					<label for="mig-url">{m['migrate.url']()}</label>
					<input
						id="mig-url"
						type="text"
						bind:value={url}
						placeholder="http://192.168.1.10:7912"
						autocapitalize="off"
						spellcheck="false"
						disabled={busy}
						oninput={() => (preview = null)}
					/>
					<p class="hint">{m['migrate.urlHint']()}</p>

					{#if needsKey}
						<label for="mig-key">{m['migrate.apiKey']()}</label>
						<PasswordInput id="mig-key" bind:value={apiKey} autocomplete="new-password" disabled={busy} />
						<p class="hint">{m['migrate.apiKeyHint']()}</p>
					{:else}
						<button type="button" class="linkish" onclick={() => (needsKey = true)}>
							{m['migrate.needsKey']()}
						</button>
					{/if}

					<div class="actions">
						<Button type="submit" variant={preview ? 'outline' : 'primary'} disabled={busy}>
							{busy && !preview ? m['migrate.checking']() : m['migrate.check']()}
						</Button>
					</div>
				</form>
			</Card>

			{#if preview}
				<div class="sec-label">{m['migrate.step.preview']()}</div>
				<Card>
					<div class="pad">
						<p class="desc">
							{m['migrate.found']({ url: preview.source_url, version: preview.source_version })}
						</p>
						<dl class="counts">
							{#each rows(preview.counts) as [label, n] (label)}
								<dt>{label}</dt>
								<dd>{n}</dd>
							{/each}
						</dl>
						<ul class="notes">
							<li>{m['migrate.note.ids']()}</li>
							<li>{m['migrate.note.source']()}</li>
							<li>{m['migrate.note.baseUrl']()}</li>
						</ul>

						{#if !preview.target_empty}
							<div class="warn" role="alert">
								<TriangleAlert size={16} />
								<span>
									{m['migrate.notEmpty']({
										vendors: preview.target_counts.vendors,
										filaments: preview.target_counts.filaments,
										spools: preview.target_counts.spools
									})}
								</span>
							</div>
						{/if}

						<div class="actions">
							<Button onclick={run} disabled={busy || !preview.target_empty}>
								{busy ? m['migrate.running']() : m['migrate.run']()}
							</Button>
						</div>
					</div>
				</Card>
			{/if}
		{/if}

		{#if error}
			<p class="error" role="alert">{error}</p>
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
	.sec-label {
		font-size: 11px;
		text-transform: uppercase;
		letter-spacing: 0.07em;
		color: var(--text-dim);
		padding: 22px 0 8px;
	}
	.desc {
		margin: 6px 0 0;
		font-size: 12.5px;
		line-height: 1.5;
		color: var(--text-2);
	}
	.pad {
		padding: 14px 16px;
	}
	.form {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 14px 16px;
	}
	.form label {
		margin-top: 6px;
		font-size: 0.8rem;
		color: var(--text-2);
	}
	.form input[type='text'] {
		height: 44px;
		padding: 0 10px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		outline: none;
	}
	.form input[type='text']:focus {
		border-color: var(--accent);
	}
	.hint {
		margin: 0;
		font-size: 11.5px;
		color: var(--text-dim);
		line-height: 1.45;
	}
	.linkish {
		align-self: flex-start;
		margin-top: 4px;
		padding: 0;
		border: 0;
		background: none;
		color: var(--accent-link);
		font: inherit;
		font-size: 12px;
		cursor: pointer;
	}
	.linkish:hover {
		text-decoration: underline;
	}
	.actions {
		display: flex;
		gap: 8px;
		margin-top: 12px;
	}
	.counts {
		display: grid;
		grid-template-columns: 1fr auto;
		gap: 6px 16px;
		margin: 12px 0 0;
		font-size: 12.5px;
	}
	.counts dt {
		color: var(--text-2);
	}
	.counts dd {
		margin: 0;
		text-align: right;
		font-variant-numeric: tabular-nums;
		color: var(--text);
	}
	.notes {
		margin: 14px 0 0;
		padding-left: 18px;
		font-size: 12px;
		line-height: 1.5;
		color: var(--text-dim);
	}
	.warn {
		display: flex;
		gap: 8px;
		align-items: flex-start;
		margin-top: 14px;
		padding: 10px 12px;
		border: 1px solid var(--danger);
		border-radius: var(--radius-sm);
		color: var(--text);
		font-size: 12.5px;
		line-height: 1.5;
	}
	.warn :global(svg) {
		flex: none;
		color: var(--danger);
		margin-top: 2px;
	}
	.headline {
		display: flex;
		align-items: center;
		gap: 8px;
		font-weight: 600;
		color: var(--accent-soft);
	}
	.error {
		margin: 12px 0 0;
		color: var(--danger);
		font-size: 0.85rem;
	}
	.notice {
		margin: 12px 0 0;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: var(--radius-sm);
		background: var(--surface-sunken);
		color: var(--text-2);
		font-size: 0.82rem;
	}
</style>
