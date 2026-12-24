<script lang="ts">
	// Try the workflow as it stands in the editor against a real spool (or filament, vendor):
	// the server runs it on copies and reports every step and every change. Nothing is saved,
	// no request is sent.
	import FlaskConical from '@lucide/svelte/icons/flask-conical';
	import Button from '../Button.svelte';
	import RunLog from './RunLog.svelte';
	import type { Definition, SimulationResult } from '$lib/api/workflows';
	import { refusal, simulate } from '$lib/api/workflows';
	import { editor } from '$lib/workflows/context';
	import { entityOf, fieldsFor } from '$lib/workflows/model';
	import { statusLabel } from '$lib/workflows/status';
	import * as m from '$lib/paraglide/messages';

	let { definition }: { definition: Definition } = $props();
	const ctx = editor();

	let entity = $derived(entityOf(ctx.catalog, definition));
	let entityId = $state<number | null>(null);
	let triggerId = $state('');
	let now = $state('');
	let changeField = $state('');
	let changeOld = $state('');
	let changeNew = $state('');
	let uid = $state('');
	let webhookBody = $state('{}');
	let busy = $state(false);
	let result = $state<SimulationResult | null>(null);
	let error = $state<string | null>(null);

	let trigger = $derived(definition.triggers.find((t) => t.id === triggerId) ?? definition.triggers[0]);
	let isChange = $derived(!!trigger && /updated|changed|threshold|weight/.test(trigger.type));
	let isTag = $derived(
		!!trigger && (trigger.type.startsWith('spool.tag_') || trigger.type.startsWith('tag.'))
	);
	let isWebhook = $derived(trigger?.type === 'webhook.received');
	let fields = $derived(entity ? fieldsFor(ctx.catalog, { entity }, {}, entity).fields : []);

	function parse(text: string): unknown {
		if (text.trim() === '') return null;
		try {
			return JSON.parse(text);
		} catch {
			return text;
		}
	}

	async function start() {
		busy = true;
		error = null;
		try {
			const inputs: Record<string, unknown> = {};
			if (trigger) inputs.trigger_id = trigger.id;
			if (entity && entityId) inputs[`${entity}_id`] = Number(entityId);
			if (now) inputs.now = new Date(now).toISOString();
			const event: Record<string, unknown> = {};
			if (isChange && changeField)
				event.changes = { [changeField]: { old: parse(changeOld), new: parse(changeNew) } };
			if (isTag && uid.trim()) event.uid = uid.trim();
			if (Object.keys(event).length) inputs.event = event;
			if (isWebhook) {
				try {
					inputs.webhook = { body: JSON.parse(webhookBody || '{}'), query: {}, headers: {} };
				} catch {
					error = m['workflows.sim.badJson']();
					return;
				}
			}
			result = await simulate($state.snapshot(definition), inputs, ctx.workflowId);
		} catch (e) {
			error = refusal(e).message;
		} finally {
			busy = false;
		}
	}
</script>

<div class="sim">
	<p class="wf-help">{m['workflows.sim.help']()}</p>
	<div class="wf-grid">
		{#if definition.triggers.length > 1}
			<label class="wf-field">
				<span class="wf-label">{m['workflows.sim.trigger']()}</span>
				<select class="wf-ctl" bind:value={triggerId}>
					{#each definition.triggers as t (t.id)}
						<option value={t.id}
							>{ctx.catalog.triggers.find((b) => b.type === t.type)?.label ?? t.type}</option
						>
					{/each}
				</select>
			</label>
		{/if}
		{#if entity}
			<label class="wf-field">
				<span class="wf-label"
					>{m['workflows.sim.entityId']({
						entity: m[`workflows.entity.${entity as 'spool' | 'filament' | 'vendor'}`]()
					})}</span
				>
				<input class="wf-ctl" type="number" min="1" bind:value={entityId} placeholder="1" />
			</label>
		{/if}
		<label class="wf-field">
			<span class="wf-label">{m['workflows.sim.now']()}</span>
			<input class="wf-ctl" type="datetime-local" bind:value={now} />
		</label>
		{#if isTag}
			<label class="wf-field">
				<span class="wf-label">{m['workflows.sim.uid']()}</span>
				<input class="wf-ctl" bind:value={uid} placeholder="04:A1:B2:C3" />
			</label>
		{/if}
		{#if isChange}
			<label class="wf-field">
				<span class="wf-label">{m['workflows.sim.changedField']()}</span>
				<select class="wf-ctl" bind:value={changeField}>
					<option value="">{m['workflows.none']()}</option>
					{#each fields as f (f.path)}<option value={f.path}>{f.label}</option>{/each}
				</select>
			</label>
			{#if changeField}
				<label class="wf-field">
					<span class="wf-label">{m['workflows.sim.old']()}</span>
					<input class="wf-ctl" bind:value={changeOld} />
				</label>
				<label class="wf-field">
					<span class="wf-label">{m['workflows.sim.new']()}</span>
					<input class="wf-ctl" bind:value={changeNew} />
				</label>
			{/if}
		{/if}
		{#if isWebhook}
			<label class="wf-field wf-wide">
				<span class="wf-label">{m['workflows.sim.webhookBody']()}</span>
				<textarea class="wf-ctl mono" rows="4" bind:value={webhookBody}></textarea>
			</label>
		{/if}
	</div>
	<div>
		<Button variant="primary" onclick={start} disabled={busy || !definition.triggers.length}>
			<FlaskConical size={14} />
			{busy ? m['workflows.sim.running']() : m['workflows.sim.start']()}
		</Button>
	</div>
	{#if error}<p class="wf-error" role="alert">{error}</p>{/if}
	{#if result}
		<section class="result" aria-live="polite">
			<h3 class="wf-section-title">
				{m['workflows.sim.result']()}
				<span class="wf-badge wf-status-{result.status}">{statusLabel(result.status)}</span>
			</h3>
			{#if result.message}<p>{result.message}</p>{/if}
			{#each result.issues ?? [] as issue (issue.path + issue.code)}
				<p class={issue.severity === 'error' ? 'wf-error' : 'wf-warning'}>{issue.message}</p>
			{/each}
			<RunLog log={result.log} />
			<h3 class="wf-section-title">{m['workflows.sim.changes']()}</h3>
			{#if result.changes.length}
				<table class="changes">
					<thead>
						<tr
							><th>{m['workflows.sim.record']()}</th><th>{m['workflows.sim.field']()}</th><th
								>{m['workflows.sim.old']()}</th
							><th>{m['workflows.sim.new']()}</th></tr
						>
					</thead>
					<tbody>
						{#each result.changes as c, i (i)}
							<tr>
								<td>{c.entity} #{c.id}</td>
								<td>{c.field}</td>
								<td class="mono">{JSON.stringify(c.old)}</td>
								<td class="mono">{JSON.stringify(c.new)}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			{:else}
				<p class="wf-dim">{m['workflows.sim.noChanges']()}</p>
			{/if}
		</section>
	{/if}
</div>

<style>
	.sim {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.result {
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.changes {
		border-collapse: collapse;
		font-size: 12.5px;
	}
	.changes th,
	.changes td {
		text-align: left;
		padding: 4px 10px 4px 0;
		border-bottom: 1px solid var(--border-soft);
	}
	.mono {
		font-family: var(--font-mono, monospace);
	}
</style>
