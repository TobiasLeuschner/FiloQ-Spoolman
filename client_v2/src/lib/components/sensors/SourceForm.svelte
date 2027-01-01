<script lang="ts">
	// Create or edit a sensor source. The token and header values are write-only: a stored one
	// shows as a placeholder, and leaving the input empty keeps it.
	import { untrack } from 'svelte';
	import Button from '../Button.svelte';
	import * as api from '$lib/api/sensors';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		source?: api.Source;
		onsave: (input: api.SourceInput) => Promise<void>;
		oncancel: () => void;
	}
	let { source, onsave, oncancel }: Props = $props();

	const initial = untrack(() => source);
	let name = $state(initial?.name ?? '');
	let kind = $state<api.SourceKind>(initial?.kind ?? 'home_assistant');
	let url = $state(initial?.url ?? '');
	let token = $state('');
	let headers = $state<{ name: string; value: string }[]>(
		(initial?.header_names ?? []).map((n) => ({ name: n, value: '' }))
	);
	let saving = $state(false);
	let testing = $state(false);
	let error = $state('');
	let tested = $state<api.TestResult | null>(null);

	function headerMap(): Record<string, string> {
		const out: Record<string, string> = {};
		for (const h of headers) if (h.name.trim()) out[h.name.trim()] = h.value;
		return out;
	}

	function input(): api.SourceInput {
		const out: api.SourceInput = { name: name.trim(), kind, url: url.trim() };
		if (kind === 'home_assistant') {
			if (token) out.token = token;
		} else {
			out.headers = headerMap();
		}
		return out;
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		saving = true;
		try {
			await onsave(input());
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			saving = false;
		}
	}

	async function test() {
		testing = true;
		tested = null;
		try {
			// A stored token cannot be sent from here; a saved source is tested by the server itself.
			tested =
				initial && !token && kind === 'home_assistant'
					? await api.testSource(initial.id)
					: await api.testUnsaved(input());
		} catch (err) {
			tested = { ok: false, error: err instanceof Error ? err.message : String(err) };
		} finally {
			testing = false;
		}
	}
</script>

<form class="form" onsubmit={submit}>
	<div class="grid">
		<label class="field">
			<span class="field-label">{m['sensors.source.name']()}</span>
			<input class="ctl" bind:value={name} required maxlength="64" />
		</label>
		<label class="field">
			<span class="field-label">{m['sensors.source.kind']()}</span>
			<select class="ctl" bind:value={kind} disabled={Boolean(initial)}>
				<option value="home_assistant">Home Assistant</option>
				<option value="http">{m['sensors.source.http']()}</option>
			</select>
		</label>
		<label class="field wide">
			<span class="field-label">{m['sensors.source.url']()}</span>
			<input
				class="ctl"
				type="url"
				bind:value={url}
				required
				placeholder={kind === 'home_assistant'
					? 'http://homeassistant.local:8123'
					: 'http://nodered.local:1880'}
			/>
		</label>
		{#if kind === 'home_assistant'}
			<label class="field wide">
				<span class="field-label">{m['sensors.source.token']()}</span>
				<input
					class="ctl"
					type="password"
					autocomplete="new-password"
					bind:value={token}
					required={!initial?.token_set}
					placeholder={initial?.token_set ? m['sensors.source.tokenStored']() : ''}
				/>
				<span class="hint">{m['sensors.source.tokenHint']()}</span>
			</label>
		{:else}
			<div class="field wide">
				<span class="field-label">{m['sensors.source.headers']()}</span>
				{#each headers as h, i (i)}
					<div class="hrow">
						<input
							class="ctl"
							bind:value={h.name}
							placeholder="X-Api-Key"
							aria-label={m['sensors.source.headerName']()}
						/>
						<input
							class="ctl"
							type="password"
							autocomplete="new-password"
							bind:value={h.value}
							placeholder={initial?.header_names.includes(h.name) ? m['sensors.source.tokenStored']() : ''}
							aria-label={m['sensors.source.headerValue']()}
						/>
						<button
							type="button"
							class="link danger"
							onclick={() => (headers = headers.filter((_, j) => j !== i))}>{m['sensors.remove']()}</button
						>
					</div>
				{/each}
				<button type="button" class="link" onclick={() => (headers = [...headers, { name: '', value: '' }])}
					>{m['sensors.source.addHeader']()}</button
				>
			</div>
		{/if}
	</div>
	{#if tested}
		<p class={tested.ok ? 'ok' : 'error'} role="status">
			{tested.ok
				? m['sensors.source.testOk']()
				: m['sensors.source.testFailed']({ error: tested.error ?? '' })}
		</p>
	{/if}
	{#if error}<p class="error" role="alert">{error}</p>{/if}
	<div class="buttons">
		<Button type="button" variant="ghost" onclick={oncancel}>{m['sensors.cancel']()}</Button>
		<Button type="button" variant="outline" onclick={test} disabled={testing || !url}>
			{testing ? m['sensors.source.testing']() : m['sensors.source.test']()}
		</Button>
		<Button type="submit" disabled={saving}>{m['sensors.save']()}</Button>
	</div>
</form>

<style>
	.form {
		padding: 14px 16px;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
		gap: 10px 14px;
	}
	.wide {
		grid-column: 1 / -1;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.field-label,
	.hint {
		font-size: 11.5px;
		color: var(--text-dim);
	}
	.ctl {
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		min-width: 0;
	}
	.hrow {
		display: flex;
		gap: 8px;
		align-items: center;
		margin-bottom: 6px;
		flex-wrap: wrap;
	}
	.hrow .ctl {
		flex: 1 1 140px;
	}
	.buttons {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		flex-wrap: wrap;
		margin-top: 12px;
	}
	.ok,
	.error {
		font-size: 12px;
		margin: 10px 0 0;
		overflow-wrap: anywhere;
	}
	.ok {
		color: var(--accent-link);
	}
	.error {
		color: var(--danger);
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
		align-self: flex-start;
	}
	.link.danger {
		color: var(--danger);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
</style>
