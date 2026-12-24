<script lang="ts">
	// Incoming webhooks: an address another system calls to start workflows. Each has its own
	// token, shown once when it is made or renewed and stored only as a hash.
	import Plus from '@lucide/svelte/icons/plus';
	import RefreshCw from '@lucide/svelte/icons/refresh-cw';
	import Trash from '@lucide/svelte/icons/trash-2';
	import CopyIcon from '@lucide/svelte/icons/copy';
	import Button from '../Button.svelte';
	import Card from '../Card.svelte';
	import Toggle from '../Toggle.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import Modal from './Modal.svelte';
	import type { Webhook } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { API_BASE } from '$lib/api/config';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { formatDateTime } from '$lib/utils/datetime';
	import * as m from '$lib/paraglide/messages';

	let hooks = $state<Webhook[] | null>(null);
	let error = $state<string | null>(null);
	let creating = $state(false);
	let newName = $state('');
	let newLimit = $state(60);
	let shownToken = $state<Webhook | null>(null);
	let rotating = $state<Webhook | null>(null);
	let deleting = $state<Webhook | null>(null);
	let busy = $state(false);

	$effect(() => {
		const ac = new AbortController();
		api
			.webhooks(ac.signal)
			.then((h) => (hooks = h))
			.catch((e) => !ac.signal.aborted && (error = api.refusal(e).message));
		return () => ac.abort();
	});

	function url(h: Webhook): string {
		const base = /^https?:/i.test(API_BASE) ? API_BASE : window.location.origin + API_BASE;
		return `${base}/workflow/hook/${h.slug}`;
	}
	function curl(h: Webhook): string {
		return [
			`curl -X POST '${url(h)}' \\`,
			`  -H 'X-Webhook-Token: ${h.token}' \\`,
			`  -H 'Content-Type: application/json' \\`,
			`  -d '{"spool_id": 1}'`
		].join('\n');
	}
	async function copyText(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			toasts.success(m['workflows.copied']());
		} catch {
			toasts.error(m['workflows.copyFailed']());
		}
	}
	function put(h: Webhook) {
		hooks = (hooks ?? []).some((x) => x.id === h.id)
			? hooks!.map((x) => (x.id === h.id ? h : x))
			: [...(hooks ?? []), h];
	}

	async function create() {
		busy = true;
		try {
			const h = await api.createWebhook({ name: newName.trim(), enabled: true, rate_limit: newLimit });
			put(h);
			creating = false;
			newName = '';
			shownToken = h;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		} finally {
			busy = false;
		}
	}
	async function rotate() {
		if (!rotating) return;
		busy = true;
		try {
			const h = await api.rotateWebhook(rotating.id);
			put(h);
			rotating = null;
			shownToken = h;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		} finally {
			busy = false;
		}
	}
	async function remove() {
		if (!deleting) return;
		busy = true;
		try {
			await api.deleteWebhook(deleting.id);
			hooks = (hooks ?? []).filter((x) => x.id !== deleting!.id);
			deleting = null;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		} finally {
			busy = false;
		}
	}
	async function toggle(h: Webhook, enabled: boolean) {
		try {
			put(await api.updateWebhook(h.id, { enabled }));
		} catch (e) {
			toasts.error(api.refusal(e).message);
		}
	}
</script>

<div class="wrap">
	<div class="toolbar">
		<p class="wf-help grow">{m['workflows.webhooks.help']()}</p>
		<Button variant="primary" onclick={() => (creating = true)}
			><Plus size={14} /> {m['workflows.webhooks.new']()}</Button
		>
	</div>
	{#if error}
		<p class="wf-error" role="alert">{error}</p>
	{:else if !hooks}
		<p class="wf-dim">{m['workflows.loading']()}</p>
	{:else}
		<Card divided>
			{#each hooks as h (h.id)}
				<div class="item">
					<div class="main">
						<span class="name">{h.name}</span>
						<span class="sub mono">{url(h)}</span>
						<span class="sub">
							{m['workflows.webhooks.calls']({ count: h.call_count })}
							{#if h.last_call}· {formatDateTime(h.last_call)} ({h.last_status}){/if}
							· {m['workflows.usedBy']({ count: h.used_by.length })}
							· {m['workflows.webhooks.limit']({ count: h.rate_limit })}
						</span>
					</div>
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.webhooks.copyUrl']()}
						title={m['workflows.webhooks.copyUrl']()}
						onclick={() => copyText(url(h))}><CopyIcon size={15} /></button
					>
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.webhooks.rotate']()}
						title={m['workflows.webhooks.rotate']()}
						onclick={() => (rotating = h)}><RefreshCw size={15} /></button
					>
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.remove']()}
						title={m['workflows.remove']()}
						onclick={() => (deleting = h)}><Trash size={15} /></button
					>
					<Toggle checked={h.enabled} ariaLabel={m['workflows.enabled']()} onchange={(v) => toggle(h, v)} />
				</div>
			{:else}
				<p class="pad wf-dim">{m['workflows.webhooks.empty']()}</p>
			{/each}
		</Card>
	{/if}
</div>

{#if creating}
	<Modal title={m['workflows.webhooks.new']()} onclose={() => (creating = false)}>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.editor.name']()} *</span>
			<input class="wf-ctl" maxlength="64" bind:value={newName} />
		</label>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.webhooks.limitLabel']()}</span>
			<input class="wf-ctl" type="number" min="1" max="600" bind:value={newLimit} />
		</label>
		{#snippet actions()}
			<Button variant="ghost" onclick={() => (creating = false)}>{m['workflows.cancel']()}</Button>
			<Button variant="primary" disabled={busy || !newName.trim()} onclick={create}
				>{m['workflows.create']()}</Button
			>
		{/snippet}
	</Modal>
{/if}

{#if shownToken?.token}
	<Modal title={m['workflows.webhooks.tokenTitle']()} onclose={() => (shownToken = null)}>
		<p>{m['workflows.webhooks.tokenOnce']()}</p>
		<div class="wf-row">
			<code class="token">{shownToken.token}</code>
			<button
				type="button"
				class="wf-icon-btn"
				aria-label={m['workflows.copy']()}
				onclick={() => copyText(shownToken!.token!)}><CopyIcon size={15} /></button
			>
		</div>
		<p class="wf-help">{m['workflows.webhooks.howToCall']()}</p>
		<pre class="wf-pre">{curl(shownToken)}</pre>
		{#snippet actions()}
			<Button variant="primary" onclick={() => (shownToken = null)}>{m['workflows.close']()}</Button>
		{/snippet}
	</Modal>
{/if}

<ConfirmDialog
	open={rotating !== null}
	title={m['workflows.webhooks.rotate']()}
	lines={[m['workflows.webhooks.rotateText']()]}
	confirmLabel={m['workflows.webhooks.rotate']()}
	{busy}
	onconfirm={rotate}
	onclose={() => (rotating = null)}
/>
<ConfirmDialog
	open={deleting !== null}
	title={m['workflows.webhooks.deleteTitle']()}
	lines={[m['workflows.webhooks.deleteText']({ count: deleting?.used_by.length ?? 0 })]}
	confirmLabel={m['workflows.remove']()}
	{busy}
	onconfirm={remove}
	onclose={() => (deleting = null)}
/>

<style>
	.wrap {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.toolbar {
		display: flex;
		gap: 12px;
		align-items: flex-start;
	}
	.grow {
		flex: 1;
		margin: 0;
	}
	.item {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 10px 14px;
		flex-wrap: wrap;
	}
	.main {
		flex: 1;
		min-width: 220px;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.name {
		font-weight: 600;
		font-size: 13.5px;
	}
	.sub {
		font-size: 12px;
		color: var(--text-dim);
		word-break: break-all;
	}
	.mono,
	.token {
		font-family: var(--font-mono, monospace);
	}
	.token {
		flex: 1;
		word-break: break-all;
		padding: 6px 8px;
		background: var(--surface-2, rgba(127, 127, 127, 0.1));
		border-radius: var(--radius-sm, 4px);
	}
	.pad {
		padding: 14px;
	}
</style>
