<script lang="ts">
	// Low-filament thresholds for single spools, filaments or materials. The most specific one
	// wins; without any, the server-wide low_spool_threshold applies.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import * as api from '$lib/api/notifications';
	import { getJson } from '$lib/api/http';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import * as m from '$lib/paraglide/messages';

	const SCOPES = ['material', 'filament', 'spool'] as const;
	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const scopeLabel = (s: string) => messages[`notifications.thresholds.scope.${s}`]?.() ?? s;

	let list = $state<api.Threshold[]>([]);
	let materials = $state<string[]>([]);
	let loaded = $state(false);
	let scope = $state<(typeof SCOPES)[number]>('material');
	let key = $state('');
	let grams = $state<number | null>(100);
	let saving = $state(false);

	async function load(signal?: AbortSignal) {
		list = await api.thresholds(signal);
		loaded = true;
	}

	$effect(() => {
		const ctl = new AbortController();
		load(ctl.signal).catch(() => {});
		getJson<string[]>('/material', {}, ctl.signal)
			.then((mat) => (materials = mat.filter(Boolean)))
			.catch(() => {});
		return () => ctl.abort();
	});

	async function save(e: SubmitEvent) {
		e.preventDefault();
		if (!key.trim() || grams == null || grams < 0) return;
		saving = true;
		try {
			await api.saveThreshold({ scope, scope_key: key.trim(), low_weight: grams });
			key = '';
			await load();
		} catch (err) {
			toasts.error(
				m['notifications.saveFailed']({ error: err instanceof Error ? err.message : String(err) })
			);
		} finally {
			saving = false;
		}
	}

	async function remove(t: api.Threshold) {
		try {
			await api.deleteThreshold(t.id);
			await load();
		} catch (err) {
			toasts.error(
				m['notifications.saveFailed']({ error: err instanceof Error ? err.message : String(err) })
			);
		}
	}
</script>

<p class="desc">{m['notifications.thresholds.desc']()}</p>

{#if auth.canEdit}
	<form class="add" onsubmit={save}>
		<label class="field">
			<span class="field-label">{m['notifications.thresholds.scope']()}</span>
			<select class="ctl" bind:value={scope}>
				{#each SCOPES as s (s)}<option value={s}>{scopeLabel(s)}</option>{/each}
			</select>
		</label>
		<label class="field">
			<span class="field-label"
				>{scope === 'material'
					? m['notifications.thresholds.material']()
					: m['notifications.thresholds.id']()}</span
			>
			{#if scope === 'material'}
				<input class="ctl" list="threshold-materials" bind:value={key} required maxlength="64" />
				<datalist id="threshold-materials">
					{#each materials as mat (mat)}<option value={mat}></option>{/each}
				</datalist>
			{:else}
				<input class="ctl" type="number" min="1" step="1" bind:value={key} required />
			{/if}
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.thresholds.grams']()}</span>
			<input class="ctl" type="number" min="0" max="100000" step="1" bind:value={grams} required />
		</label>
		<Button type="submit" disabled={saving}>{m['notifications.thresholds.save']()}</Button>
	</form>
{/if}

<Card divided>
	{#if !loaded}
		<div class="row dim">{m['notifications.loading']()}</div>
	{:else if list.length === 0}
		<div class="row dim">{m['notifications.thresholds.empty']()}</div>
	{:else}
		{#each list as t (t.id)}
			<div class="row">
				<span>{scopeLabel(t.scope)}: <strong>{t.scope_key}</strong></span>
				<span class="g">{t.low_weight} g</span>
				{#if auth.canEdit}
					<button class="link danger" onclick={() => remove(t)}>{m['notifications.delete']()}</button>
				{/if}
			</div>
		{/each}
	{/if}
</Card>

<style>
	.desc {
		font-size: 12px;
		color: var(--text-dim);
		margin: 0 0 12px;
	}
	.add {
		display: flex;
		flex-wrap: wrap;
		gap: 10px 14px;
		align-items: flex-end;
		margin-bottom: 12px;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
	.field-label {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.ctl {
		height: 44px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		width: 160px;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 12px;
		padding: 10px 16px;
		font-size: 13px;
	}
	.row > span:first-child {
		flex: 1;
	}
	.g {
		font-variant-numeric: tabular-nums;
		color: var(--text-2);
	}
	.dim {
		color: var(--text-muted);
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12px;
		color: var(--accent-link);
	}
	.link.danger {
		color: var(--danger);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
</style>
