<script lang="ts">
	// Restore in two steps: check the backup (integrity, versions, what it would change), then
	// confirm. The server makes a safety backup first and replaces everything in one
	// transaction; afterwards everyone is signed out, so the page reloads.
	import Button from '../Button.svelte';
	import Checkbox from '../Checkbox.svelte';
	import * as api from '$lib/api/backups';
	import { HttpError } from '$lib/api/http';
	import { formatDateTime } from '$lib/utils/datetime';
	import { keyPart } from '$lib/utils/messageKey';
	import * as m from '$lib/paraglide/messages';

	let { backup, onclose }: { backup: api.Backup; onclose: () => void } = $props();

	let passphrase = $state('');
	let inspection = $state<api.Inspection | null>(null);
	let checking = $state(false);
	let error = $state('');
	let understood = $state(false);
	let restoring = $state(false);
	let done = $state<api.RestoreResult | null>(null);

	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const signatureLabel = (s: string) => messages[`backups.signature.${keyPart(s)}`]?.() ?? s;

	async function check(e?: SubmitEvent) {
		e?.preventDefault();
		checking = true;
		error = '';
		try {
			inspection = await api.inspect(backup.id, passphrase || null);
		} catch (err) {
			if (err instanceof HttpError && err.status === 401) error = m['backups.restore.wrongPassphrase']();
			else error = err instanceof Error ? err.message : String(err);
		} finally {
			checking = false;
		}
	}

	async function run() {
		restoring = true;
		error = '';
		try {
			done = await api.restore(backup.id, passphrase || null);
			// Sessions were replaced along with everything else.
			setTimeout(() => window.location.reload(), 4000);
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			restoring = false;
		}
	}

	// Inspect right away when no passphrase is needed.
	$effect(() => {
		if (!backup.encrypted) void check();
	});

	let changes = $derived(
		(inspection?.tables ?? []).filter((t) => t.backup_rows !== t.current_rows || t.backup_rows > 0)
	);
</script>

<div class="wizard" role="region" aria-label={m['backups.restore.title']()}>
	<div class="head">
		<h3>{m['backups.restore.titleFor']({ date: formatDateTime(backup.created) })}</h3>
		<button class="link" onclick={onclose} disabled={restoring}>{m['backups.close']()}</button>
	</div>

	{#if done}
		<p class="ok" role="status">{m['backups.restore.done']({ id: done.safety_backup })}</p>
		{#each done.warnings as w, i (i)}<p class="warn">{w}</p>{/each}
		<p class="dim">{m['backups.restore.reloading']()}</p>
	{:else}
		{#if backup.encrypted}
			<form class="pass" onsubmit={check}>
				<label class="field">
					<span class="field-label">{m['backups.restore.passphrase']()}</span>
					<input class="ctl" type="password" autocomplete="off" bind:value={passphrase} required />
				</label>
				<Button type="submit" variant="outline" disabled={checking || !passphrase}
					>{m['backups.restore.check']()}</Button
				>
			</form>
		{/if}

		{#if checking}<p class="dim" aria-busy="true">{m['backups.restore.checking']()}</p>{/if}
		{#if error}<p class="err" role="alert">{error}</p>{/if}

		{#if inspection}
			<dl class="facts">
				<dt>{m['backups.restore.created']()}</dt>
				<dd>{formatDateTime(inspection.created)}</dd>
				<dt>{m['backups.restore.version']()}</dt>
				<dd>{inspection.app_version ?? '—'} · {inspection.schema_revision ?? '—'}</dd>
				<dt>{m['backups.restore.database']()}</dt>
				<dd>{inspection.database ?? '—'}</dd>
				<dt>{m['backups.restore.origin']()}</dt>
				<dd>{signatureLabel(inspection.signature)}</dd>
				<dt>{m['backups.restore.integrity']()}</dt>
				<dd>{m['backups.restore.integrityOk']()}</dd>
			</dl>

			{#each inspection.problems as p, i (i)}<p class="err">{p}</p>{/each}
			{#each inspection.warnings as w, i (i)}<p class="warn">{w}</p>{/each}

			{#if changes.length}
				<div class="table-wrap">
					<table>
						<thead>
							<tr>
								<th>{m['backups.restore.table']()}</th>
								<th class="r">{m['backups.restore.now']()}</th>
								<th class="r">{m['backups.restore.after']()}</th>
							</tr>
						</thead>
						<tbody>
							{#each changes as t (t.name)}
								<tr class:diff={t.backup_rows !== t.current_rows}>
									<td>{t.name}</td>
									<td class="r">{t.current_rows}</td>
									<td class="r">{t.backup_rows}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}

			{#if inspection.compatible}
				<div class="confirm">
					<p>{m['backups.restore.explain']()}</p>
					<Checkbox label={m['backups.restore.understood']()} bind:checked={understood} />
					<Button variant="danger" disabled={!understood || restoring} onclick={run}>
						{restoring ? m['backups.restore.running']() : m['backups.restore.run']()}
					</Button>
				</div>
			{:else}
				<p class="err">{m['backups.restore.incompatible']()}</p>
			{/if}
		{/if}
	{/if}
</div>

<style>
	.wizard {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
		background: var(--surface-2);
	}
	.head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	h3 {
		font-size: 13.5px;
		margin: 0;
	}
	.pass {
		display: flex;
		gap: 10px;
		align-items: flex-end;
		flex-wrap: wrap;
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
		height: 40px;
		padding: 0 8px;
		border: 1px solid var(--border-input);
		border-radius: var(--radius-sm);
		background: var(--input-bg);
		color: var(--text);
		font: inherit;
		font-size: 12.5px;
		width: 260px;
		max-width: 100%;
	}
	.facts {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 4px 16px;
		margin: 0;
		font-size: 12.5px;
	}
	dt {
		color: var(--text-dim);
	}
	dd {
		margin: 0;
		overflow-wrap: anywhere;
	}
	.table-wrap {
		max-height: 260px;
		overflow: auto;
		border: 1px solid var(--border-soft);
		border-radius: var(--radius-md);
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 12.5px;
	}
	th,
	td {
		padding: 4px 8px;
		text-align: left;
		border-bottom: 1px solid var(--border-soft);
	}
	th {
		color: var(--text-dim);
		font-weight: 500;
		position: sticky;
		top: 0;
		background: var(--surface-2);
	}
	.r {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	tr.diff td {
		font-weight: 600;
	}
	.confirm {
		border: 1px solid var(--danger);
		border-radius: var(--radius-md);
		padding: 10px 12px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		align-items: flex-start;
	}
	.confirm p {
		margin: 0;
		font-size: 12.5px;
	}
	.err {
		color: var(--danger);
		font-size: 12.5px;
		margin: 0;
	}
	.warn {
		color: var(--text-muted);
		font-size: 12.5px;
		margin: 0;
	}
	.ok {
		font-size: 13px;
		margin: 0;
	}
	.dim {
		color: var(--text-dim);
		font-size: 12.5px;
		margin: 0;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
</style>
