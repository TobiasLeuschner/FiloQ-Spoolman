<script lang="ts">
	// Create or edit one delivery channel. The fields come from the provider's own
	// description on the server, so a new provider needs no change here. Secret fields are
	// write-only: when one is already stored the input stays empty and says so, and leaving
	// it empty keeps the stored value.
	import { untrack } from 'svelte';
	import Button from '../Button.svelte';
	import Toggle from '../Toggle.svelte';
	import * as api from '$lib/api/notifications';
	import { eventLabel, fieldLabel, optionLabel, providerLabel, severityLabel } from './labels';
	import * as m from '$lib/paraglide/messages';

	interface Props {
		providers: api.Provider[];
		events: api.EventInfo[];
		channel?: api.Channel;
		onsave: (input: api.ChannelInput) => Promise<void>;
		oncancel: () => void;
	}
	let { providers, events, channel, onsave, oncancel }: Props = $props();

	// The form edits a copy, taken once when it opens.
	const initial = untrack(() => channel);
	let name = $state(initial?.name ?? '');
	let provider = $state(initial?.provider ?? untrack(() => providers[0]?.name) ?? 'webhook');
	let enabled = $state(initial?.enabled ?? true);
	let config = $state<Record<string, unknown>>({ ...(initial?.config ?? {}) });
	let secrets = $state<Record<string, string>>({});
	let cleared = $state<string[]>([]);
	let allEvents = $state(initial?.events == null);
	let chosen = $state<string[]>(initial?.events ?? []);
	let minSeverity = $state<api.Severity>(initial?.min_severity ?? 'info');
	let mode = $state<'instant' | 'digest'>(initial?.mode ?? 'instant');
	let digestHour = $state(initial?.digest_hour ?? 8);
	let saving = $state(false);
	let error = $state('');

	let spec = $derived(providers.find((p) => p.name === provider));

	// Defaults for a provider's fields, when it is picked for a new channel.
	$effect(() => {
		if (initial || !spec) return;
		const next: Record<string, unknown> = {};
		for (const f of spec.fields) if (!f.secret && f.default != null) next[f.key] = f.default;
		config = next;
		secrets = {};
	});

	function listText(v: unknown): string {
		return Array.isArray(v) ? v.join(', ') : typeof v === 'string' ? v : '';
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		saving = true;
		const outSecrets: Record<string, unknown> = {};
		for (const [k, v] of Object.entries(secrets)) if (v) outSecrets[k] = v;
		for (const k of cleared) outSecrets[k] = null;
		const outConfig: Record<string, unknown> = {};
		for (const f of spec?.fields ?? []) {
			if (f.secret) continue;
			const v = config[f.key];
			if (v === undefined || v === '') continue;
			if (f.kind === 'list') {
				outConfig[f.key] = listText(v)
					.split(/[,;\s]+/)
					.map((s) => s.trim())
					.filter(Boolean);
			} else if (f.kind === 'number') {
				outConfig[f.key] = Number(v);
			} else outConfig[f.key] = v;
		}
		try {
			await onsave({
				name: name.trim(),
				...(initial ? {} : { provider }),
				enabled,
				config: outConfig,
				secrets: outSecrets,
				events: allEvents ? null : chosen,
				min_severity: minSeverity,
				mode,
				digest_hour: Number(digestHour)
			});
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			saving = false;
		}
	}

	function toggleEvent(name: string, on: boolean) {
		chosen = on ? [...chosen, name] : chosen.filter((n) => n !== name);
	}
</script>

<form class="form" onsubmit={submit}>
	<div class="grid">
		<label class="field">
			<span class="field-label">{m['notifications.channels.name']()}</span>
			<input class="ctl" bind:value={name} required maxlength="64" />
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.channels.provider']()}</span>
			<select class="ctl" bind:value={provider} disabled={Boolean(initial)}>
				{#each providers as p (p.name)}<option value={p.name}>{providerLabel(p.name)}</option>{/each}
			</select>
		</label>

		{#each spec?.fields ?? [] as f (f.key)}
			<label class="field">
				<span class="field-label">
					{fieldLabel(f.key)}{f.required ? ' *' : ''}
				</span>
				{#if f.secret}
					{@const stored = initial?.secrets_set.includes(f.key) && !cleared.includes(f.key)}
					<input
						class="ctl"
						type="password"
						autocomplete="new-password"
						bind:value={secrets[f.key]}
						required={f.required && !stored}
						placeholder={stored ? m['notifications.channels.secretStored']() : ''}
					/>
					{#if stored && !f.required}
						<button type="button" class="link small" onclick={() => (cleared = [...cleared, f.key])}>
							{m['notifications.channels.secretClear']()}
						</button>
					{/if}
				{:else if f.kind === 'select'}
					<select class="ctl" bind:value={config[f.key]}>
						{#each f.options as o (o)}<option value={o}>{optionLabel(o)}</option>{/each}
					</select>
				{:else if f.kind === 'list'}
					<input
						class="ctl"
						value={listText(config[f.key])}
						oninput={(e) => (config[f.key] = e.currentTarget.value)}
						required={f.required}
						placeholder={m['notifications.channels.listHint']()}
					/>
				{:else if f.kind === 'number'}
					<input class="ctl" type="number" bind:value={config[f.key]} required={f.required} />
				{:else}
					<input
						class="ctl"
						type={f.kind === 'url' ? 'url' : 'text'}
						bind:value={config[f.key]}
						required={f.required}
					/>
				{/if}
			</label>
		{/each}

		<label class="field">
			<span class="field-label">{m['notifications.channels.minSeverity']()}</span>
			<select class="ctl" bind:value={minSeverity}>
				{#each api.SEVERITIES as s (s)}<option value={s}>{severityLabel(s)}</option>{/each}
			</select>
		</label>
		<label class="field">
			<span class="field-label">{m['notifications.channels.mode']()}</span>
			<select class="ctl" bind:value={mode}>
				<option value="instant">{m['notifications.channels.instant']()}</option>
				<option value="digest">{m['notifications.channels.digest']()}</option>
			</select>
		</label>
		{#if mode === 'digest'}
			<label class="field">
				<span class="field-label">{m['notifications.channels.digestHour']()}</span>
				<input class="ctl" type="number" min="0" max="23" bind:value={digestHour} />
			</label>
		{/if}
	</div>

	<fieldset>
		<legend>{m['notifications.channels.events']()}</legend>
		<label class="inline"
			><input type="radio" bind:group={allEvents} value={true} />
			{m['notifications.channels.allEvents']()}</label
		>
		<label class="inline"
			><input type="radio" bind:group={allEvents} value={false} />
			{m['notifications.channels.someEvents']()}</label
		>
		{#if !allEvents}
			<div class="events">
				{#each events as e (e.name)}
					<label class="inline">
						<input
							type="checkbox"
							checked={chosen.includes(e.name)}
							onchange={(ev) => toggleEvent(e.name, ev.currentTarget.checked)}
						/>
						{eventLabel(e.name)}
					</label>
				{/each}
			</div>
		{/if}
	</fieldset>

	<div class="foot">
		<span class="enabled">
			<Toggle
				checked={enabled}
				ariaLabel={m['notifications.channels.enabled']()}
				onchange={(v) => (enabled = v)}
			/>
			{m['notifications.channels.enabled']()}
		</span>
		<span class="spacer"></span>
		{#if error}<span class="err" role="alert">{error}</span>{/if}
		<Button variant="ghost" onclick={oncancel}>{m['notifications.cancel']()}</Button>
		<Button type="submit" disabled={saving}>{m['notifications.save']()}</Button>
	</div>
</form>

<style>
	.form {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
		gap: 10px 14px;
		align-items: end;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.field-label {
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
	fieldset {
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
		padding: 8px 12px;
		margin: 0;
	}
	legend {
		font-size: 11.5px;
		color: var(--text-dim);
		padding: 0 4px;
	}
	.inline {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font-size: 12.5px;
		margin-right: 16px;
		min-height: 32px;
	}
	.events {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
	}
	.foot {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px;
	}
	.enabled {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		font-size: 12.5px;
	}
	.spacer {
		flex: 1;
	}
	.err {
		color: var(--danger);
		font-size: 12px;
		overflow-wrap: anywhere;
	}
	.link {
		all: unset;
		cursor: pointer;
		color: var(--accent-link);
	}
	.link.small {
		font-size: 11.5px;
	}
</style>
