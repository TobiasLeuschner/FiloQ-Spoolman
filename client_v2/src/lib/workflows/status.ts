// Labels of run and step statuses.
import * as m from '$lib/paraglide/messages';

export function statusLabel(status: string | null | undefined): string {
	switch (status) {
		case 'pending':
			return m['workflows.status.pending']();
		case 'scheduled':
			return m['workflows.status.scheduled']();
		case 'running':
			return m['workflows.status.running']();
		case 'success':
			return m['workflows.status.success']();
		case 'partial':
			return m['workflows.status.partial']();
		case 'skipped':
			return m['workflows.status.skipped']();
		case 'failed':
			return m['workflows.status.failed']();
		case 'cancelled':
			return m['workflows.status.cancelled']();
		case 'invalid':
			return m['workflows.status.invalid']();
		case 'ok':
			return m['workflows.status.ok']();
		case 'info':
			return m['workflows.status.info']();
		case 'simulated':
			return m['workflows.status.simulated']();
		case 'waiting':
			return m['workflows.status.waiting']();
		case 'truncated':
			return m['workflows.status.truncated']();
		default:
			return status ?? '—';
	}
}
