<script lang="ts">
	/* eslint-disable svelte/no-navigation-without-resolve --
	   Download hrefs are API URLs, not app routes. */
	import Card from '$components/Card.svelte';
	import Button from '$components/Button.svelte';
	import Pagination from '$components/Pagination.svelte';
	import ConfirmDialog from '$components/ConfirmDialog.svelte';
	import RestoreWizard from '$components/backups/RestoreWizard.svelte';
	import BackupSettings from '$components/backups/BackupSettings.svelte';
	import Lock from '@lucide/svelte/icons/lock';
	import Upload from '@lucide/svelte/icons/upload';
	import * as api from '$lib/api/backups';
	import { isAbortError } from '$lib/api/http';
	import { auth } from '$lib/stores/auth.svelte';
	import { toasts } from '$lib/stores/toasts.svelte';
	import { dateLocale, formatDateTime } from '$lib/utils/datetime';
	import { keyPart } from '$lib/utils/messageKey';
	import * as m from '$lib/paraglide/messages';

	let admin = $derived(!auth.enabled || auth.isAdmin);
	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const kindLabel = (k: string) => messages[`backups.kind.${keyPart(k)}`]?.() ?? k;
	const statusLabel = (k: string) => messages[`backups.status.${keyPart(k)}`]?.() ?? k;

	let tab = $state<'list' | 'settings'>('list');
	let items = $state<api.Backup[]>([]);
	let total = $state(0);
	let page = $state(1);
	let pageSize = $state(20);
	let loading = $state(true);
	let failed = $state(false);
	let reload = $state(0);
	let note = $state('');
	let creating = $state(false);
	let uploading = $state(false);
	let restoring = $state<api.Backup | null>(null);
	let deleting = $state<api.Backup | null>(null);
	let deleteRemote = $state(false);
	let busy = $state(false);
	let remoteTarget = $state<api.RemoteTarget | null>(null);
	const TARGET_NAMES: Record<api.RemoteTarget, string> = { s3: 'S3', webdav: 'WebDAV', ftp: 'FTP' };
	let remoteFiles = $state<api.RemoteFile[]>([]);
	let remoteError = $state('');

	$effect(() => {
		if (!admin) return;
		void reload;
		const offset = (page - 1) * pageSize;
		const limit = pageSize;
		const ctl = new AbortController();
		loading = true;
		failed = false;
		api
			.list(limit, offset, ctl.signal)
			.then((res) => {
				items = res.items;
				total = res.total;
				loading = false;
			})
			.catch((e) => {
				if (isAbortError(e, ctl.signal)) return;
				failed = true;
				loading = false;
			});
		return () => ctl.abort();
	});

	function failure(e: unknown) {
		return e instanceof Error ? e.message : String(e);
	}

	async function createNow() {
		creating = true;
		try {
			const b = await api.create(note.trim() || null);
			note = '';
			if (b.status === 'success') toasts.success(m['backups.created']());
			else toasts.error(m['backups.createFailed']({ error: b.error ?? '' }));
			page = 1;
			reload++;
		} catch (e) {
			toasts.error(m['backups.createFailed']({ error: failure(e) }));
		} finally {
			creating = false;
		}
	}

	async function uploadFile(file: File | undefined) {
		if (!file) return;
		uploading = true;
		try {
			await api.upload(file);
			toasts.success(m['backups.uploaded']());
			page = 1;
			reload++;
		} catch (e) {
			toasts.error(failure(e));
		} finally {
			uploading = false;
		}
	}

	async function confirmDelete() {
		if (!deleting) return;
		busy = true;
		try {
			await api.remove(deleting.id, deleteRemote);
			deleting = null;
			reload++;
		} catch (e) {
			toasts.error(failure(e));
		} finally {
			busy = false;
		}
	}

	async function browse(name: api.RemoteTarget) {
		remoteTarget = name;
		remoteFiles = [];
		remoteError = '';
		try {
			remoteFiles = await api.remoteList(name);
		} catch (e) {
			remoteError = failure(e);
		}
	}

	async function fetchRemote(file: string) {
		if (!remoteTarget) return;
		busy = true;
		try {
			await api.remoteFetch(remoteTarget, file);
			toasts.success(m['backups.fetched']());
			remoteTarget = null;
			reload++;
		} catch (e) {
			toasts.error(failure(e));
		} finally {
			busy = false;
		}
	}

	function size(bytes: number | null | undefined): string {
		if (bytes == null) return '—';
		const units = ['B', 'KB', 'MB', 'GB'];
		let v = bytes;
		let i = 0;
		while (v >= 1024 && i < units.length - 1) {
			v /= 1024;
			i++;
		}
		return (
			new Intl.NumberFormat(dateLocale(), { maximumFractionDigits: i ? 1 : 0 }).format(v) + ' ' + units[i]
		);
	}

	/** Whether copies were uploaded elsewhere; "local" is this server's own folder. */
	function remoteCopies(b: api.Backup): boolean {
		return Object.keys(b.targets ?? {}).some((name) => name !== 'local');
	}

	function targetsText(b: api.Backup): string {
		return Object.entries(b.targets ?? {})
			.filter(([name]) => name !== 'local')
			.map(([name, state]) => (state === 'ok' ? `${name} ✓` : `${name}: ${state}`))
			.join(' · ');
	}
</script>

<svelte:head>
	<title>{m['documentTitle.backups']()}</title>
</svelte:head>

<div class="page scroll-y">
	<div class="wrap">
		<h1 class="title">{m['backups.title']()}</h1>
		<p class="desc">{m['backups.desc']()}</p>

		{#if !admin}
			<p class="desc">{m['auth.forbidden']()}</p>
		{:else}
			<div class="tabs" role="tablist" aria-label={m['backups.title']()}>
				<button role="tab" class="tab" aria-selected={tab === 'list'} onclick={() => (tab = 'list')}
					>{m['backups.tab.list']()}</button
				>
				<button role="tab" class="tab" aria-selected={tab === 'settings'} onclick={() => (tab = 'settings')}
					>{m['backups.tab.settings']()}</button
				>
			</div>

			{#if tab === 'settings'}
				<BackupSettings />
			{:else}
				<div class="actions">
					<input
						class="ctl"
						bind:value={note}
						maxlength="256"
						placeholder={m['backups.notePlaceholder']()}
						aria-label={m['backups.notePlaceholder']()}
					/>
					<Button disabled={creating} onclick={createNow}>
						{creating ? m['backups.creating']() : m['backups.createNow']()}
					</Button>
					<label class="upload">
						<Upload size={14} />
						{uploading ? m['backups.uploading']() : m['backups.upload']()}
						<input
							type="file"
							accept=".fqbak"
							disabled={uploading}
							onchange={(e) => {
								void uploadFile(e.currentTarget.files?.[0]);
								e.currentTarget.value = '';
							}}
						/>
					</label>
					<button class="link" onclick={() => browse('s3')}>{m['backups.fromS3']()}</button>
					<button class="link" onclick={() => browse('webdav')}>{m['backups.fromWebdav']()}</button>
					<button class="link" onclick={() => browse('ftp')}>{m['backups.fromFtp']()}</button>
				</div>

				{#if remoteTarget}
					<Card>
						<div class="remote">
							<div class="remote-head">
								<strong>{m['backups.remoteTitle']({ target: TARGET_NAMES[remoteTarget] })}</strong>
								<button class="link" onclick={() => (remoteTarget = null)}>{m['backups.close']()}</button>
							</div>
							{#if remoteError}
								<p class="err">{remoteError}</p>
							{:else if remoteFiles.length === 0}
								<p class="dim">{m['backups.remoteEmpty']()}</p>
							{:else}
								{#each remoteFiles as f (f.name)}
									<div class="remote-row">
										<span class="mono">{f.name}</span>
										<span class="dim">{size(f.size)} · {formatDateTime(f.modified)}</span>
										<button class="link" disabled={busy} onclick={() => fetchRemote(f.name)}
											>{m['backups.fetch']()}</button
										>
									</div>
								{/each}
							{/if}
						</div>
					</Card>
				{/if}

				<Card divided>
					{#if loading && items.length === 0}
						<div class="row dim">{m['backups.loading']()}</div>
					{:else if failed}
						<div class="row err" role="alert">{m['backups.loadFailed']()}</div>
					{:else if items.length === 0}
						<div class="row dim">{m['backups.empty']()}</div>
					{:else}
						{#each items as b (b.id)}
							<div class="row">
								<div class="info">
									<div class="name">
										{formatDateTime(b.created)}
										<span class="badge">{kindLabel(b.kind)}</span>
										{#if b.status !== 'success'}<span class="badge bad">{statusLabel(b.status)}</span>{/if}
										{#if b.encrypted}<span class="badge" title={m['backups.encrypted']()}
												><Lock size={11} /> {m['backups.encrypted']()}</span
											>{/if}
										{#if !b.local}<span class="badge">{m['backups.notLocal']()}</span>{/if}
									</div>
									<div class="sub">
										{[size(b.size), b.app_version ? `v${b.app_version}` : '', b.note ?? '', targetsText(b)]
											.filter(Boolean)
											.join(' · ')}
									</div>
									{#if b.error}<div class="err small">{b.error}</div>{/if}
								</div>
								<div class="row-actions">
									{#if b.local && b.status === 'success'}
										<a class="link" href={api.downloadUrl(b.id)} download>{m['backups.download']()}</a>
										<button class="link" onclick={() => (restoring = b)}
											>{m['backups.restoreAction']()}</button
										>
									{/if}
									<button
										class="link danger"
										onclick={() => {
											deleteRemote = false;
											deleting = b;
										}}>{m['backups.delete']()}</button
									>
									{#if remoteCopies(b)}
										<button
											class="link danger"
											onclick={() => {
												deleteRemote = true;
												deleting = b;
											}}>{m['backups.deleteEverywhere']()}</button
										>
									{/if}
								</div>
							</div>
							{#if restoring?.id === b.id}
								<RestoreWizard backup={b} onclose={() => (restoring = null)} />
							{/if}
						{/each}
					{/if}
				</Card>

				{#if total > pageSize}
					<Pagination
						{page}
						{pageSize}
						{total}
						onpage={(p) => (page = p)}
						onpagesize={(s) => {
							pageSize = s;
							page = 1;
						}}
					/>
				{/if}
			{/if}
		{/if}
	</div>
</div>

<ConfirmDialog
	open={deleting !== null}
	title={m['backups.deleteTitle']()}
	lines={[
		m['backups.deleteBody']({ date: formatDateTime(deleting?.created) }),
		...(deleteRemote ? [m['backups.deleteRemoteBody']()] : [])
	]}
	confirmLabel={m['backups.delete']()}
	onconfirm={confirmDelete}
	onclose={() => (deleting = null)}
	{busy}
/>

<style>
	.page {
		flex: 1;
		min-height: 0;
		padding: 22px 24px 48px;
	}
	.wrap {
		max-width: 900px;
		margin: 0 auto;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.title {
		font-weight: 700;
		font-size: 16px;
		margin: 0;
	}
	.desc {
		margin: 3px 0 2px;
		font-size: 12px;
		color: var(--text-dim);
	}
	.tabs {
		display: flex;
		gap: 4px;
		border-bottom: 1px solid var(--border);
	}
	.tab {
		all: unset;
		cursor: pointer;
		padding: 10px 12px;
		font-size: 13px;
		color: var(--text-muted);
		border-bottom: 2px solid transparent;
		margin-bottom: -1px;
	}
	.tab[aria-selected='true'] {
		color: var(--text);
		border-bottom-color: var(--accent);
		font-weight: 600;
	}
	.tab:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 10px 14px;
		align-items: center;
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
		width: 240px;
		max-width: 100%;
	}
	.upload {
		position: relative;
		display: inline-flex;
		align-items: center;
		gap: 5px;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
		min-height: 40px;
	}
	.upload:focus-within {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.upload input {
		position: absolute;
		width: 1px;
		height: 1px;
		opacity: 0;
	}
	.row {
		display: flex;
		gap: 12px;
		padding: 12px 16px;
		align-items: flex-start;
	}
	.info {
		flex: 1;
		min-width: 0;
	}
	.name {
		font-size: 13.5px;
		font-weight: 600;
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: center;
	}
	.badge {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		font-size: 11px;
		font-weight: 400;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-sm);
		padding: 0 5px;
		color: var(--text-muted);
	}
	.badge.bad {
		border-color: var(--danger);
		color: var(--danger);
	}
	.sub {
		font-size: 12px;
		color: var(--text-muted);
		margin-top: 2px;
		overflow-wrap: anywhere;
	}
	.row-actions {
		flex: none;
		display: flex;
		gap: 14px;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
	a.link {
		text-decoration: none;
	}
	.link.danger {
		color: var(--danger);
	}
	.link:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.dim {
		color: var(--text-dim);
		font-size: 12.5px;
	}
	.err {
		color: var(--danger);
		font-size: 12.5px;
	}
	.small {
		font-size: 12px;
		margin-top: 2px;
	}
	.remote {
		padding: 12px 16px;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.remote-head {
		display: flex;
		justify-content: space-between;
	}
	.remote-row {
		display: flex;
		gap: 12px;
		align-items: baseline;
		flex-wrap: wrap;
		font-size: 12.5px;
	}
	.mono {
		font-family: var(--font-mono);
		overflow-wrap: anywhere;
	}
	@media (max-width: 640px) {
		.page {
			padding: 16px 12px 40px;
		}
		.row {
			flex-wrap: wrap;
		}
	}
</style>
