# Backups and restore

*Settings → Data → Backups* in the web client. **Administrators only**: no other user, and no API
key, can make, download, upload or restore a backup, or see the backup settings.

## What a backup holds

Everything of the data model, with all ids: vendors, filaments, spools and their history,
locations, settings, extra fields and their values, NFC tags, stocktakes, users with their
permissions and password hashes, API key records, the audit log, notifications with their channels,
thresholds and preferences, and the import journal. Printed QR labels, NFC tags and the active
spool in Moonraker stay valid after a restore.

Not included: signed-in sessions (a restore signs everyone out), idempotency records (they live
24 hours), and this instance's own backup list and backup settings. Backup target credentials
and the encryption passphrase are never part of a backup.

The file (`.fqbak`) is a zip of JSON Lines, one file per table, and a manifest with the format
version, the database schema revision, row counts and a SHA-256 checksum per table. JSON rather
than a database dump, so a backup made on SQLite restores into PostgreSQL, MySQL/MariaDB or
CockroachDB, and the other way round. The manifest is signed with a key derived from the
instance secret, so a restore can tell a backup of this instance from one made elsewhere or
changed afterwards, and warns about the latter.

Reading is consistent: a native SQLite snapshot on SQLite, one `REPEATABLE READ` transaction on
PostgreSQL and MySQL/MariaDB, a serializable transaction on CockroachDB. Printing and booking can go
on while a backup runs.

## Making backups

* **Now**: *Create backup*, with an optional note.
* **Scheduled**: off, hourly, daily or weekly, at a time (and weekday) in the notification time
  zone. A failed scheduled backup is tried again after an hour and reported as `backup_failed`.
* **Retention**: keep the newest *n* backups (default 14) and/or those younger than *n* days. The
  same rule is applied at every remote target. Uploaded backups are never deleted automatically;
  of the safety backups made before a restore, the newest three are kept.
* **Compression**: zip level 0–9 (default 6).
* **Encryption** (optional): with a passphrase, the whole file is encrypted with AES-256-GCM in
  authenticated chunks (key from scrypt; at least 12 characters). A wrong passphrase is told apart from a damaged file.
  **Without the passphrase an encrypted backup cannot be restored** – keep it somewhere else than
  the server. The passphrase is stored encrypted on the server so scheduled backups can use it.

### Where backups go

| Target | |
| --- | --- |
| Local | `<SPOOLMAN_DIR_BACKUPS>/filoq` (in Docker `/home/app/.local/share/spoolman/backups/filoq`). The path cannot be changed through the web client, so an administrator account cannot be used to write files elsewhere on the server. For a **NAS**, mount it there as a volume. |
| S3-compatible | AWS S3, MinIO, Backblaze B2, Cloudflare R2, Wasabi, Garage: endpoint, region, bucket, optional prefix, path-style addressing, access key, secret key. |
| WebDAV | Nextcloud, ownCloud, Synology, any WebDAV server: URL of a folder, username, password. |
| FTP / FTPS | A NAS, router or web host: server, port, username, password, folder (created if missing). Explicit FTPS (TLS) is the default and the certificate is verified; verification can be turned off for a self-signed certificate on your own network. Plain FTP sends the password and the backup unencrypted and has to be chosen on purpose. Implicit FTPS (port 990) and SFTP are not supported. |

Every backup is written locally first and then copied to the selected remote targets. *Test*
lists the backups at the target, which needs working credentials. Remote targets go through the
same address checks as notification channels (http/https only, no redirects, no cloud metadata
addresses, loopback only with `SPOOLMAN_OUTBOUND_ALLOW_LOOPBACK=TRUE`). FTP gets the same address
check on its host; in passive mode the data connection always goes to the server's own address,
never to one the server announces. FTPS data connections resume the control connection's TLS
session, which vsftpd, FileZilla Server and many NAS require. Credentials are encrypted at rest
and never shown again.

Docker example with a NAS share mounted on the host:

```yaml
services:
  spoolman:
    image: ghcr.io/tobiasleuschner/filoq-spoolman:latest
    volumes:
      - ./data:/home/app/.local/share/spoolman
      - /mnt/nas/spoolman-backups:/home/app/.local/share/spoolman/backups
```

## Restoring

Restore replaces **all** data with the backup's. There is no partial restore: a spool without its
filament, or a history without its spool, would leave the database inconsistent.

1. Pick a backup from the list, upload a `.fqbak` file (up to `SPOOLMAN_BACKUP_UPLOAD_LIMIT_MB`,
   default 1024 MB) or fetch one from a remote target.
2. **Check**: the server verifies the checksums and the signature, reads the format and schema
   version and compares the backup with the current data (rows per table, now and in the
   backup). It refuses backups of a newer or unknown FiloQ Spoolman version and backups that lack
   a column the current schema requires. Backups of older versions are restored into the current
   schema.
3. **Confirm** that everything will be replaced (and give the passphrase, if encrypted).
4. The server makes a **safety backup** of the current data. If that fails, nothing is restored.
5. It switches to **maintenance mode**: new requests get 503 with `Retry-After`, websockets are
   closed, running requests are allowed to finish. Moonraker and the FiloQ app retry by
   themselves.
6. All tables are replaced **in one transaction**. If anything fails, the transaction is rolled
   back and the data is as before.
7. Maintenance mode ends; everyone has to sign in again (sessions are not restored).

Notification channel credentials are encrypted with the instance secret: after a restore on the
same instance they keep working, on another instance they must be entered again (the channel
says so). User passwords and API keys are stored as hashes and keep working everywhere.

## The old automatic backup

Spoolman's own nightly SQLite copy (`SPOOLMAN_AUTOMATIC_BACKUP`, files in
`<SPOOLMAN_DIR_BACKUPS>/spoolman.db.*`) still works as before and is independent of this. It only
exists for SQLite and is restored by replacing the database file by hand. The new backups cannot
read these files, and Spoolman cannot read `.fqbak` files.

## Limits

* Uploads to and downloads from S3/WebDAV hold the file in memory; very large instances (hundreds
  of MB of history) need that much RAM for the copy. FTP streams the file.
* A backup can only be restored into the same or a newer FiloQ Spoolman version.
* Archives are checked before they are read: at most 4 GB uncompressed, a compression ratio of at
  most 200 per member, so a crafted file cannot fill the disk.
