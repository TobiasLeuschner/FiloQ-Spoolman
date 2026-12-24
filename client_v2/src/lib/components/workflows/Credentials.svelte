<script lang="ts">
	// Saved credentials for HTTP steps. Secrets go in and are never shown again; each set is
	// bound to host names, and a step whose address points elsewhere is refused.
	import Plus from '@lucide/svelte/icons/plus';
	import Pencil from '@lucide/svelte/icons/pencil';
	import Trash from '@lucide/svelte/icons/trash-2';
	import Button from '../Button.svelte';
	import Card from '../Card.svelte';
	import ConfirmDialog from '../ConfirmDialog.svelte';
	import Modal from './Modal.svelte';
	import type { Credential, CredentialInput } from '$lib/api/workflows';
	import * as api from '$lib/api/workflows';
	import { toasts } from '$lib/stores/toasts.svelte';
	import * as m from '$lib/paraglide/messages';

	type Kind = Credential['kind'];

	let items = $state<Credential[] | null>(null);
	let error = $state<string | null>(null);
	let editing = $state<Credential | 'new' | null>(null);
	let deleting = $state<Credential | null>(null);
	let busy = $state(false);

	// The form.
	let name = $state('');
	let kind = $state<Kind>('bearer');
	let hosts = $state('');
	let username = $state('');
	let password = $state('');
	let token = $state('');
	let key = $state('');
	let keyWhere = $state<'header' | 'query'>('header');
	let keyName = $state('X-API-Key');
	let headers = $state<{ key: string; value: string }[]>([{ key: '', value: '' }]);

	$effect(() => {
		const ac = new AbortController();
		api
			.credentials(ac.signal)
			.then((c) => (items = c))
			.catch((e) => !ac.signal.aborted && (error = api.refusal(e).message));
		return () => ac.abort();
	});

	function kindLabel(k: string): string {
		switch (k) {
			case 'basic':
				return m['workflows.cred.basic']();
			case 'bearer':
				return m['workflows.cred.bearer']();
			case 'api_key':
				return m['workflows.cred.apiKey']();
			default:
				return m['workflows.cred.headers']();
		}
	}

	function open(c: Credential | 'new') {
		editing = c;
		const existing = c === 'new' ? null : c;
		name = existing?.name ?? '';
		kind = existing?.kind ?? 'bearer';
		hosts = existing?.allowed_hosts.join(', ') ?? '';
		username = password = token = key = '';
		const cfg = (existing?.config ?? {}) as { header?: string; query?: string };
		keyWhere = cfg.query ? 'query' : 'header';
		keyName = cfg.query ?? cfg.header ?? 'X-API-Key';
		headers = [{ key: '', value: '' }];
	}

	async function submit() {
		if (!editing) return;
		const secrets: Record<string, unknown> = {};
		if (kind === 'basic') {
			if (username) secrets.username = username;
			if (password) secrets.password = password;
		} else if (kind === 'bearer') {
			if (token) secrets.token = token;
		} else if (kind === 'api_key') {
			if (key) secrets.key = key;
		} else {
			const h = Object.fromEntries(headers.filter((x) => x.key.trim()).map((x) => [x.key.trim(), x.value]));
			if (Object.keys(h).length) secrets.headers = h;
		}
		const config = kind === 'api_key' ? { [keyWhere]: keyName.trim() } : {};
		const allowed_hosts = hosts
			.split(/[\s,;]+/)
			.map((h) => h.trim())
			.filter(Boolean);
		busy = true;
		try {
			if (editing === 'new') {
				const input: CredentialInput = { name: name.trim(), kind, config, secrets, allowed_hosts };
				items = [...(items ?? []), await api.createCredential(input)];
			} else {
				const id = editing.id;
				const updated = await api.updateCredential(id, { name: name.trim(), config, secrets, allowed_hosts });
				items = (items ?? []).map((x) => (x.id === id ? updated : x));
			}
			editing = null;
			toasts.success(m['workflows.cred.saved']());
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
			await api.deleteCredential(deleting.id);
			items = (items ?? []).filter((x) => x.id !== deleting!.id);
			deleting = null;
		} catch (e) {
			toasts.error(api.refusal(e).message);
		} finally {
			busy = false;
		}
	}

	let isNew = $derived(editing === 'new');
	let secretHint = $derived(isNew ? '' : m['workflows.cred.keepSecret']());
</script>

<div class="wrap">
	<div class="toolbar">
		<p class="wf-help grow">{m['workflows.cred.help']()}</p>
		<Button variant="primary" onclick={() => open('new')}
			><Plus size={14} /> {m['workflows.cred.new']()}</Button
		>
	</div>
	{#if error}
		<p class="wf-error" role="alert">{error}</p>
	{:else if !items}
		<p class="wf-dim">{m['workflows.loading']()}</p>
	{:else}
		<Card divided>
			{#each items as c (c.id)}
				<div class="item">
					<div class="main">
						<span class="name">{c.name}</span>
						<span class="sub"
							>{kindLabel(c.kind)} · {c.allowed_hosts.join(', ')} · {m['workflows.usedBy']({
								count: c.used_by.length
							})}</span
						>
					</div>
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.edit']()}
						title={m['workflows.edit']()}
						onclick={() => open(c)}><Pencil size={15} /></button
					>
					<button
						type="button"
						class="wf-icon-btn"
						aria-label={m['workflows.remove']()}
						title={m['workflows.remove']()}
						onclick={() => (deleting = c)}><Trash size={15} /></button
					>
				</div>
			{:else}
				<p class="pad wf-dim">{m['workflows.cred.empty']()}</p>
			{/each}
		</Card>
	{/if}
</div>

{#if editing}
	<Modal
		title={isNew ? m['workflows.cred.new']() : m['workflows.cred.edit']()}
		onclose={() => (editing = null)}
	>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.editor.name']()} *</span>
			<input class="wf-ctl" maxlength="64" bind:value={name} />
		</label>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.cred.kind']()}</span>
			<select class="wf-ctl" bind:value={kind} disabled={!isNew}>
				{#each ['bearer', 'basic', 'api_key', 'headers'] as k (k)}<option value={k}>{kindLabel(k)}</option
					>{/each}
			</select>
		</label>
		<label class="wf-field">
			<span class="wf-label">{m['workflows.cred.hosts']()} *</span>
			<input class="wf-ctl" bind:value={hosts} placeholder="api.example.com, 192.168.1.20" />
			<span class="wf-help">{m['workflows.cred.hostsHelp']()}</span>
		</label>
		{#if kind === 'basic'}
			<label class="wf-field">
				<span class="wf-label">{m['workflows.cred.username']()}</span>
				<input class="wf-ctl" autocomplete="off" bind:value={username} placeholder={secretHint} />
			</label>
			<label class="wf-field">
				<span class="wf-label">{m['workflows.cred.password']()}</span>
				<input
					class="wf-ctl"
					type="password"
					autocomplete="new-password"
					bind:value={password}
					placeholder={secretHint}
				/>
			</label>
		{:else if kind === 'bearer'}
			<label class="wf-field">
				<span class="wf-label">{m['workflows.cred.token']()}</span>
				<input
					class="wf-ctl"
					type="password"
					autocomplete="off"
					bind:value={token}
					placeholder={secretHint}
				/>
			</label>
		{:else if kind === 'api_key'}
			<div class="wf-row">
				<label class="wf-field">
					<span class="wf-label">{m['workflows.cred.sendAs']()}</span>
					<select class="wf-ctl" bind:value={keyWhere}>
						<option value="header">{m['workflows.cred.asHeader']()}</option>
						<option value="query">{m['workflows.cred.asQuery']()}</option>
					</select>
				</label>
				<label class="wf-field">
					<span class="wf-label">{m['workflows.cred.keyName']()}</span>
					<input class="wf-ctl" bind:value={keyName} />
				</label>
			</div>
			<label class="wf-field">
				<span class="wf-label">{m['workflows.cred.key']()}</span>
				<input class="wf-ctl" type="password" autocomplete="off" bind:value={key} placeholder={secretHint} />
			</label>
		{:else}
			<span class="wf-label">{m['workflows.cred.headers']()}</span>
			{#each headers as h, i (i)}
				<div class="wf-row">
					<input
						class="wf-ctl"
						aria-label={m['workflows.kv.name']()}
						placeholder="X-Token"
						bind:value={h.key}
					/>
					<input
						class="wf-ctl"
						type="password"
						autocomplete="off"
						aria-label={m['workflows.kv.value']()}
						bind:value={h.value}
					/>
				</div>
			{/each}
			<button type="button" class="wf-link" onclick={() => (headers = [...headers, { key: '', value: '' }])}
				>{m['workflows.kv.add']()}</button
			>
			{#if !isNew}<span class="wf-help">{secretHint}</span>{/if}
		{/if}
		{#if !isNew && typeof editing === 'object' && editing.secrets_set.length}
			<p class="wf-help">{m['workflows.cred.stored']({ keys: editing.secrets_set.join(', ') })}</p>
		{/if}
		{#snippet actions()}
			<Button variant="ghost" onclick={() => (editing = null)}>{m['workflows.cancel']()}</Button>
			<Button variant="primary" disabled={busy || !name.trim() || !hosts.trim()} onclick={submit}
				>{m['workflows.save']()}</Button
			>
		{/snippet}
	</Modal>
{/if}

<ConfirmDialog
	open={deleting !== null}
	title={m['workflows.cred.deleteTitle']()}
	lines={[
		deleting?.used_by.length
			? m['workflows.cred.inUse']({ count: deleting.used_by.length })
			: m['workflows.cred.deleteText']()
	]}
	confirmLabel={deleting?.used_by.length ? undefined : m['workflows.remove']()}
	onconfirm={deleting?.used_by.length ? undefined : remove}
	{busy}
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
	}
	.main {
		flex: 1;
		min-width: 0;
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
	}
	.pad {
		padding: 14px;
	}
</style>
