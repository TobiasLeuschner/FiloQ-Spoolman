import { summary, type Summary } from '$lib/api/notifications';

// The unread count behind the bell in the top bar. Polled rather than pushed: it is one
// small request a minute, it needs no socket of its own, and it pauses while the tab is
// hidden. Views that change notifications call refresh() so the bell follows at once.

const POLL_MS = 60_000;

class NotificationStore {
	summary = $state<Summary | null>(null);
	#timer: ReturnType<typeof setInterval> | null = null;
	#users = 0;

	get unread(): number {
		return this.summary?.unread ?? 0;
	}

	async refresh(): Promise<void> {
		try {
			this.summary = await summary();
		} catch {
			// Signed out, no permission, or offline: no badge rather than a stale one.
			this.summary = null;
		}
	}

	#onVisible = () => {
		if (document.visibilityState === 'visible') void this.refresh();
	};

	/** Start polling; returns the matching stop. Reference-counted, so callers may nest. */
	start(): () => void {
		if (this.#users++ === 0 && typeof window !== 'undefined') {
			void this.refresh();
			this.#timer = setInterval(() => {
				if (document.visibilityState === 'visible') void this.refresh();
			}, POLL_MS);
			document.addEventListener('visibilitychange', this.#onVisible);
		}
		return () => {
			if (--this.#users === 0 && this.#timer) {
				clearInterval(this.#timer);
				this.#timer = null;
				document.removeEventListener('visibilitychange', this.#onVisible);
			}
		};
	}
}

export const notifications = new NotificationStore();
