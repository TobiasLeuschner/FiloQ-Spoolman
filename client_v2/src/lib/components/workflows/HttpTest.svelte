<script lang="ts">
	// "Try request" for an HTTP step: fill in its variables for a spool and show what would be
	// sent, or send it and show the answer. Secrets appear masked.
	import Button from '../Button.svelte';
	import * as api from '$lib/api/workflows';
	import { editor } from '$lib/workflows/context';
	import { entityOf } from '$lib/workflows/model';
	import * as m from '$lib/paraglide/messages';

	let { config }: { config: Record<string, unknown> } = $props();
	const ctx = editor();

	let open = $state(false);
	let entityId = $state<number | null>(null);
	let busy = $state(false);
	let result = $state<Awaited<ReturnType<typeof api.httpTest>> | null>(null);
	let error = $state<string | null>(null);
	let entity = $derived(entityOf(ctx.catalog, ctx.definition));

	async function go(send: boolean) {
		busy = true;
		error = null;
		try {
			const inputs: Record<string, unknown> = {};
			if (entity && entityId) inputs[`${entity}_id`] = Number(entityId);
			result = await api.httpTest($state.snapshot(config), inputs, send);
		} catch (e) {
			error = api.refusal(e).message;
		} finally {
			busy = false;
		}
	}
	function requestText(r: {
		method: string;
		url: string;
		headers: Record<string, string>;
		body: string | null;
	}) {
		const headers = Object.entries(r.headers).map(([k, v]) => `${k}: ${v}`);
		return [`${r.method} ${r.url}`, ...headers, ...(r.body ? ['', r.body] : [])].join('\n');
	}
	function show(v: unknown): string {
		return typeof v === 'string' ? v : JSON.stringify(v, null, 2);
	}
</script>

{#if !open}
	<button type="button" class="wf-link" onclick={() => (open = true)}>{m['workflows.http.try']()}</button>
{:else}
	<div class="try">
		<div class="wf-row">
			{#if entity}
				<label class="wf-field">
					<span class="wf-label"
						>{m['workflows.sim.entityId']({
							entity: m[`workflows.entity.${entity as 'spool' | 'filament' | 'vendor'}`]()
						})}</span
					>
					<input class="wf-ctl" type="number" min="1" bind:value={entityId} />
				</label>
			{/if}
			<Button variant="outline" disabled={busy} onclick={() => go(false)}
				>{m['workflows.http.preview']()}</Button
			>
			<Button variant="primary" disabled={busy} onclick={() => go(true)}>{m['workflows.http.send']()}</Button>
		</div>
		{#if error}<p class="wf-error" role="alert">{error}</p>{/if}
		{#if result}
			{#if result.error}<p class="wf-error" role="alert">{result.error}</p>{/if}
			{#if result.missing?.length}
				<p class="wf-warning">{m['workflows.http.missing']({ names: result.missing.join(', ') })}</p>
			{/if}
			{#if result.request}
				<pre class="wf-pre">{requestText(result.request)}</pre>
			{/if}
			{#if result.response}
				<p>
					<span class="wf-badge {result.ok ? 'success' : 'danger'}">{result.response.status}</span>
					<span class="wf-dim">{result.response.duration_ms} ms</span>
				</p>
				<pre class="wf-pre">{show(result.response.body)}</pre>
			{/if}
		{/if}
	</div>
{/if}

<style>
	.try {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px;
		border: 1px dashed var(--border-strong);
		border-radius: var(--radius-md);
	}
	.wf-row {
		align-items: flex-end;
	}
</style>
