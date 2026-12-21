<script lang="ts">
	// Schedule, retention, encryption and remote targets. Credentials are write-only: the
	// server says which are stored, never what they are.
	import Card from '../Card.svelte';
	import Button from '../Button.svelte';
	import Checkbox from '../Checkbox.svelte';
	import * as api from '$lib/api/backups';
	import { dateLocale } from '$lib/utils/datetime';
	import { toasts } from '$lib/stores/toasts.svelte';
	import * as m from '$lib/paraglide/messages';

	let { onsaved }: { onsaved?: () => void } = $props();

	let loaded = $state(false);
	let folder = $state('');
	let stored = $state<api.ConfigResponse['secrets_set']>({ passphrase: false, s3: [], webdav: [], ftp: [] });
	let cfg = $state<api.BackupConfig>({
		schedule: 'off',
		time: '03:00',
		weekday: 0,
		keep_count: 14,
		keep_days: 0,
		compression: 6,
		encrypt: false,
		upload_to: [],
		s3: null,
		webdav: null,
		ftp: null
	});
	let useS3 = $state(false);
	let useWebdav = $state(false);
	let useFtp = $state(false);
	let s3 = $state<api.S3Config>({
		endpoint: '',
		bucket: '',
		region: 'us-east-1',
		prefix: '',
		path_style: true
	});
	let webdav = $state<api.WebDavConfig>({ url: '', username: '' });
	let ftp = $state<api.FtpConfig>({
		host: '',
		port: 21,
		username: '',
		folder: '/',
		security: 'tls',
		verify_tls: true
	});
	const NO_SECRETS = { passphrase: '', access_key: '', secret_key: '', password: '', ftp_password: '' };
	let secrets = $state({ ...NO_SECRETS });
	let saving = $state(false);
	let error = $state('');
	let testing = $state<string | null>(null);

	function apply(res: api.ConfigResponse) {
		cfg = res.config;
		stored = res.secrets_set;
		folder = res.local_folder;
		useS3 = res.config.s3 !== null;
		useWebdav = res.config.webdav !== null;
		useFtp = res.config.ftp != null;
		if (res.config.s3) s3 = { ...res.config.s3 };
		if (res.config.webdav) webdav = { ...res.config.webdav };
		if (res.config.ftp) ftp = { ...res.config.ftp };
		secrets = { ...NO_SECRETS };
		loaded = true;
	}

	$effect(() => {
		const ctl = new AbortController();
		api
			.getConfig(ctl.signal)
			.then(apply)
			.catch(() => {});
		return () => ctl.abort();
	});

	async function save(e: SubmitEvent) {
		e.preventDefault();
		saving = true;
		error = '';
		const patch: api.SecretsPatch = {};
		if (secrets.passphrase) patch.passphrase = secrets.passphrase;
		if (secrets.access_key || secrets.secret_key) {
			patch.s3 = {};
			if (secrets.access_key) patch.s3.access_key = secrets.access_key;
			if (secrets.secret_key) patch.s3.secret_key = secrets.secret_key;
		}
		if (secrets.password) patch.webdav = { password: secrets.password };
		if (secrets.ftp_password) patch.ftp = { password: secrets.ftp_password };
		const enabled: Record<api.RemoteTarget, boolean> = { s3: useS3, webdav: useWebdav, ftp: useFtp };
		const uploads = cfg.upload_to.filter((t) => enabled[t]);
		try {
			apply(
				await api.saveConfig(
					{
						...cfg,
						keep_count: Number(cfg.keep_count),
						keep_days: Number(cfg.keep_days),
						compression: Number(cfg.compression),
						weekday: Number(cfg.weekday),
						upload_to: uploads,
						s3: useS3 ? s3 : null,
						webdav: useWebdav ? webdav : null,
						ftp: useFtp ? { ...ftp, port: Number(ftp.port) } : null
					},
					patch
				)
			);
			toasts.success(m['backups.settings.saved']());
			onsaved?.();
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			saving = false;
		}
	}

	async function test(name: api.RemoteTarget) {
		testing = name;
		try {
			// What the form shows now, saved or not.
			const res =
				name === 's3'
					? await api.testTarget('s3', s3, { access_key: secrets.access_key, secret_key: secrets.secret_key })
					: name === 'webdav'
						? await api.testTarget('webdav', webdav, { password: secrets.password })
						: await api.testTarget(
								'ftp',
								{ ...ftp, port: Number(ftp.port) },
								{ password: secrets.ftp_password }
							);
			if (res.ok) toasts.success(m['backups.settings.testOk']());
			else toasts.error(m['backups.settings.testFailed']({ error: res.error ?? '' }));
		} catch (err) {
			toasts.error(err instanceof Error ? err.message : String(err));
		} finally {
			testing = null;
		}
	}

	function toggleUpload(name: api.RemoteTarget, on: boolean) {
		cfg.upload_to = on ? [...new Set([...cfg.upload_to, name])] : cfg.upload_to.filter((t) => t !== name);
	}

	const messages = m as unknown as Record<string, (() => string) | undefined>;
	const everyLabel = (s: string) => messages[`backups.settings.every.${s}`]?.() ?? s;
	const WEEKDAYS = [0, 1, 2, 3, 4, 5, 6];
	function weekdayName(i: number): string {
		// 2024-01-01 was a Monday, matching the server's 0 = Monday.
		return new Intl.DateTimeFormat(dateLocale(), { weekday: 'long' }).format(new Date(2024, 0, 1 + i));
	}
</script>

{#if !loaded}
	<p class="dim">{m['backups.loading']()}</p>
{:else}
	<form onsubmit={save}>
		<Card>
			<div class="pad">
				<h3>{m['backups.settings.schedule']()}</h3>
				<div class="grid">
					<label class="field">
						<span class="field-label">{m['backups.settings.frequency']()}</span>
						<select class="ctl" bind:value={cfg.schedule}>
							{#each ['off', 'hourly', 'daily', 'weekly'] as s (s)}
								<option value={s}>{everyLabel(s)}</option>
							{/each}
						</select>
					</label>
					{#if cfg.schedule === 'daily' || cfg.schedule === 'weekly'}
						<label class="field">
							<span class="field-label">{m['backups.settings.time']()}</span>
							<input class="ctl" type="time" bind:value={cfg.time} required />
						</label>
					{/if}
					{#if cfg.schedule === 'weekly'}
						<label class="field">
							<span class="field-label">{m['backups.settings.weekday']()}</span>
							<select class="ctl" bind:value={cfg.weekday}>
								{#each WEEKDAYS as d (d)}<option value={d}>{weekdayName(d)}</option>{/each}
							</select>
						</label>
					{/if}
				</div>
				<p class="dim small">{m['backups.settings.folder']({ folder })}</p>

				<h3>{m['backups.settings.retention']()}</h3>
				<div class="grid">
					<label class="field">
						<span class="field-label">{m['backups.settings.keepCount']()}</span>
						<input class="ctl" type="number" min="1" max="1000" bind:value={cfg.keep_count} required />
					</label>
					<label class="field">
						<span class="field-label">{m['backups.settings.keepDays']()}</span>
						<input class="ctl" type="number" min="0" max="3650" bind:value={cfg.keep_days} required />
					</label>
					<label class="field">
						<span class="field-label">{m['backups.settings.compression']()}</span>
						<input class="ctl" type="number" min="0" max="9" bind:value={cfg.compression} required />
					</label>
				</div>
				<p class="dim small">{m['backups.settings.retentionHint']()}</p>

				<h3>{m['backups.settings.encryption']()}</h3>
				<Checkbox label={m['backups.settings.encrypt']()} bind:checked={cfg.encrypt} />
				<label class="field">
					<span class="field-label">{m['backups.settings.passphrase']()}</span>
					<input
						class="ctl wide"
						type="password"
						autocomplete="new-password"
						minlength="12"
						bind:value={secrets.passphrase}
						placeholder={stored.passphrase ? m['backups.settings.stored']() : ''}
						required={cfg.encrypt && !stored.passphrase}
					/>
				</label>
				<p class="dim small">{m['backups.settings.passphraseHint']()}</p>
			</div>
		</Card>

		<Card>
			<div class="pad">
				<h3>{m['backups.settings.targets']()}</h3>
				<Checkbox label={m['backups.settings.useS3']()} bind:checked={useS3} />
				{#if useS3}
					<div class="grid">
						<label class="field"
							><span class="field-label">{m['backups.settings.endpoint']()}</span>
							<input
								class="ctl"
								type="url"
								bind:value={s3.endpoint}
								required
								placeholder="https://s3.example.com"
							/></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.bucket']()}</span>
							<input class="ctl" bind:value={s3.bucket} required /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.region']()}</span>
							<input class="ctl" bind:value={s3.region} /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.prefix']()}</span>
							<input class="ctl" bind:value={s3.prefix} placeholder="filoq/" /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.accessKey']()}</span>
							<input
								class="ctl"
								type="password"
								autocomplete="off"
								bind:value={secrets.access_key}
								placeholder={stored.s3.includes('access_key') ? m['backups.settings.stored']() : ''}
							/></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.secretKey']()}</span>
							<input
								class="ctl"
								type="password"
								autocomplete="off"
								bind:value={secrets.secret_key}
								placeholder={stored.s3.includes('secret_key') ? m['backups.settings.stored']() : ''}
							/></label
						>
					</div>
					<Checkbox label={m['backups.settings.pathStyle']()} bind:checked={s3.path_style} />
					<div class="row">
						<Checkbox
							label={m['backups.settings.uploadEach']()}
							checked={cfg.upload_to.includes('s3')}
							onchange={(on) => toggleUpload('s3', on)}
						/>
						<button type="button" class="link" disabled={testing !== null} onclick={() => test('s3')}
							>{m['backups.settings.test']()}</button
						>
					</div>
				{/if}

				<Checkbox label={m['backups.settings.useWebdav']()} bind:checked={useWebdav} />
				{#if useWebdav}
					<div class="grid">
						<label class="field"
							><span class="field-label">{m['backups.settings.folderUrl']()}</span>
							<input
								class="ctl"
								type="url"
								bind:value={webdav.url}
								required
								placeholder="https://cloud.example.com/remote.php/dav/files/me/backups/"
							/></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.username']()}</span>
							<input class="ctl" bind:value={webdav.username} autocomplete="off" /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.password']()}</span>
							<input
								class="ctl"
								type="password"
								autocomplete="off"
								bind:value={secrets.password}
								placeholder={stored.webdav.includes('password') ? m['backups.settings.stored']() : ''}
							/></label
						>
					</div>
					<div class="row">
						<Checkbox
							label={m['backups.settings.uploadEach']()}
							checked={cfg.upload_to.includes('webdav')}
							onchange={(on) => toggleUpload('webdav', on)}
						/>
						<button type="button" class="link" disabled={testing !== null} onclick={() => test('webdav')}
							>{m['backups.settings.test']()}</button
						>
					</div>
				{/if}
				<Checkbox label={m['backups.settings.useFtp']()} bind:checked={useFtp} />
				{#if useFtp}
					<div class="grid">
						<label class="field"
							><span class="field-label">{m['backups.settings.host']()}</span>
							<input class="ctl" bind:value={ftp.host} required placeholder="nas.local" /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.port']()}</span>
							<input class="ctl" type="number" min="1" max="65535" bind:value={ftp.port} required /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.username']()}</span>
							<input class="ctl" bind:value={ftp.username} autocomplete="off" /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.password']()}</span>
							<input
								class="ctl"
								type="password"
								autocomplete="off"
								bind:value={secrets.ftp_password}
								placeholder={stored.ftp?.includes('password') ? m['backups.settings.stored']() : ''}
							/></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.ftpFolder']()}</span>
							<input class="ctl" bind:value={ftp.folder} placeholder="/backups/filoq" /></label
						>
						<label class="field"
							><span class="field-label">{m['backups.settings.security']()}</span>
							<select class="ctl" bind:value={ftp.security}>
								<option value="tls">{m['backups.settings.securityTls']()}</option>
								<option value="plain">{m['backups.settings.securityPlain']()}</option>
							</select></label
						>
					</div>
					{#if ftp.security === 'tls'}
						<Checkbox label={m['backups.settings.verifyTls']()} bind:checked={ftp.verify_tls} />
						{#if !ftp.verify_tls}<p class="warn small">{m['backups.settings.verifyTlsOff']()}</p>{/if}
					{:else}
						<p class="warn small">{m['backups.settings.plainWarning']()}</p>
					{/if}
					<div class="row">
						<Checkbox
							label={m['backups.settings.uploadEach']()}
							checked={cfg.upload_to.includes('ftp')}
							onchange={(on) => toggleUpload('ftp', on)}
						/>
						<button type="button" class="link" disabled={testing !== null} onclick={() => test('ftp')}
							>{m['backups.settings.test']()}</button
						>
					</div>
				{/if}
				<p class="dim small">{m['backups.settings.targetsHint']()}</p>
			</div>
		</Card>

		<div class="foot">
			{#if error}<span class="err" role="alert">{error}</span>{/if}
			<Button type="submit" disabled={saving}>{m['backups.settings.save']()}</Button>
		</div>
	</form>
{/if}

<style>
	form {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.pad {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 8px 0 0;
	}
	h3:first-child {
		margin-top: 0;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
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
	.ctl.wide {
		max-width: 360px;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 16px;
		flex-wrap: wrap;
	}
	.dim {
		color: var(--text-dim);
	}
	.warn {
		color: var(--danger);
	}
	.small {
		font-size: 12px;
		margin: 0;
	}
	.link {
		all: unset;
		cursor: pointer;
		font-size: 12.5px;
		color: var(--accent-link);
	}
	.foot {
		display: flex;
		justify-content: flex-end;
		align-items: center;
		gap: 12px;
	}
	.err {
		color: var(--danger);
		font-size: 12.5px;
	}
</style>
