"""SQLAlchemy data models."""

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text, false
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# The three `extra` collections below MUST NOT go back to lazy="joined".
#
# A spool listing joins spool -> filament -> vendor, so joined eager loading of all
# three `extra` collections multiplies their rows together: with ~12 spool, ~9
# filament and ~9 vendor extra fields, one spool costs ~1000 result rows. Measured
# on a 4911-spool database, a single `GET /spool?limit=30` made SQLite materialize
# 35674 wide rows and took 431 ms (1358 ms at limit=100) — most of it spent in
# SQLAlchemy de-duplicating those rows back into 30 objects.
#
# selectin loading fetches each collection in one extra `WHERE id IN (...)` query
# instead, so nothing multiplies: the same request drops to 12 ms / 23 ms (5
# queries instead of 2) with byte-identical responses.


class Base(AsyncAttrs, DeclarativeBase):
    pass


class Vendor(Base):
    __tablename__ = "vendor"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    registered: Mapped[datetime] = mapped_column()
    name: Mapped[str] = mapped_column(String(64))
    empty_spool_weight: Mapped[float | None] = mapped_column(comment="The weight of an empty spool.")
    comment: Mapped[str | None] = mapped_column(String(1024))
    filaments: Mapped[list["Filament"]] = relationship(back_populates="vendor")
    external_id: Mapped[str | None] = mapped_column(String(256))
    extra: Mapped[list["VendorField"]] = relationship(
        back_populates="vendor",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
    )


class Filament(Base):
    __tablename__ = "filament"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    registered: Mapped[datetime] = mapped_column()
    name: Mapped[str | None] = mapped_column(String(64))
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendor.id"))
    vendor: Mapped[Optional["Vendor"]] = relationship(back_populates="filaments")
    spools: Mapped[list["Spool"]] = relationship(back_populates="filament")
    material: Mapped[str | None] = mapped_column(String(64))
    price: Mapped[float | None] = mapped_column()
    density: Mapped[float] = mapped_column()
    diameter: Mapped[float] = mapped_column()
    weight: Mapped[float | None] = mapped_column(comment="The filament weight of a full spool (net weight).")
    spool_weight: Mapped[float | None] = mapped_column(comment="The weight of an empty spool.")
    article_number: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(String(1024))
    settings_extruder_temp: Mapped[int | None] = mapped_column(comment="Overridden extruder temperature.")
    settings_bed_temp: Mapped[int | None] = mapped_column(comment="Overridden bed temperature.")
    color_hex: Mapped[str | None] = mapped_column(String(8))
    multi_color_hexes: Mapped[str | None] = mapped_column(String(128))
    multi_color_direction: Mapped[str | None] = mapped_column(String(16))
    external_id: Mapped[str | None] = mapped_column(String(256))
    extra: Mapped[list["FilamentField"]] = relationship(
        back_populates="filament",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
    )
    # selectin like `extra` and Spool.tags. Every response carrying a filament carries its tags,
    # a spool listing included since each spool embeds its filament, so this is one extra
    # `WHERE filament_id IN (...)` per listing rather than a join that multiplies rows.
    tags: Mapped[list["Tag"]] = relationship(
        back_populates="filament",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
    )


class Spool(Base):
    __tablename__ = "spool"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    registered: Mapped[datetime] = mapped_column()
    first_used: Mapped[datetime | None] = mapped_column()
    last_used: Mapped[datetime | None] = mapped_column()
    price: Mapped[float | None] = mapped_column()
    filament_id: Mapped[int] = mapped_column(ForeignKey("filament.id"))
    filament: Mapped["Filament"] = relationship(back_populates="spools")
    initial_weight: Mapped[float | None] = mapped_column()
    spool_weight: Mapped[float | None] = mapped_column()
    used_weight: Mapped[float] = mapped_column()
    location: Mapped[str | None] = mapped_column(String(64))
    lot_nr: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(String(1024))
    archived: Mapped[bool | None] = mapped_column()
    extra: Mapped[list["SpoolField"]] = relationship(
        back_populates="spool",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
    )
    # selectin for the same reason as `extra` above: a spool listing already joins
    # filament and vendor, and a joined collection here would multiply against the
    # extra-field rows.
    tags: Mapped[list["Tag"]] = relationship(
        back_populates="spool",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
    )


class Setting(Base):
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    value: Mapped[str] = mapped_column(Text())
    last_updated: Mapped[datetime] = mapped_column()


class VendorField(Base):
    __tablename__ = "vendor_field"

    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendor.id"), primary_key=True, index=True)
    vendor: Mapped["Vendor"] = relationship(back_populates="extra")
    key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    value: Mapped[str] = mapped_column(Text())


class FilamentField(Base):
    __tablename__ = "filament_field"

    filament_id: Mapped[int] = mapped_column(ForeignKey("filament.id"), primary_key=True, index=True)
    filament: Mapped["Filament"] = relationship(back_populates="extra")
    key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    value: Mapped[str] = mapped_column(Text())


class SpoolField(Base):
    __tablename__ = "spool_field"

    spool_id: Mapped[int] = mapped_column(ForeignKey("spool.id"), primary_key=True, index=True)
    spool: Mapped["Spool"] = relationship(back_populates="extra")
    key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    value: Mapped[str] = mapped_column(Text())


class LocationId(Base):
    """The stable id of a location, for labels that must survive a rename.

    A location stays a string on a spool (`Spool.location`), which external clients read and
    write as such. This table only gives each name a number: a rename moves the name and keeps
    the number, so a printed QR code keeps pointing at the same shelf. A row outlives the last
    spool in its location, so a name that comes back gets its old number back.

    The name is deliberately not unique. Merging two locations by renaming one onto the other
    keeps both numbers, so the labels of both still open the merged location; it is listed under
    its lowest number.
    """

    __tablename__ = "location_id"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Sized to match Spool.location, which is what it holds.
    name: Mapped[str] = mapped_column(String(64), index=True)


class LocationField(Base):
    """An extra field value of a location.

    A location is a string on a spool (`Spool.location`), not a table, so there is no row to
    point a foreign key at: the value is keyed by the location's name, like `Tag.target_value`.
    Renaming a location moves its values along.
    """

    __tablename__ = "location_field"

    # Sized to match Spool.location, which is what it holds.
    location: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)
    value: Mapped[str] = mapped_column(Text())


class Tag(Base):
    """A physical NFC/RFID tag, and the thing tapping it should bring up.

    Many tags per target is a real case rather than a hypothetical: copying a Prusa NFC-V
    tag's payload onto an NTAG215 so a PN532 can read it leaves one spool carrying two
    physical tags with two different UIDs (#776).

    The unique index on `uid` is the point of the table -- one physical tag means exactly
    one thing, enforced. It only means that because every write goes through
    `spoolman.tags.normalize_uid`; see the module docstring there.

    ## Why the target is not just `spool_id`

    Spools and filaments are tagged today. The columns are wider than that because the
    shapes a tag might point at are not all rows, and finding that out after release would
    mean altering a populated table's nullability on four databases:

    * `spool_id` / `filament_id` -- targets that ARE rows, so they are real foreign keys
      and the database keeps them honest.
    * `target_value` -- targets that are not rows at all. A location in Spoolman is a
      string on a spool (`Spool.location`), not a table, so a tag that means "show me
      Shelf A" can only carry the value. Adding such a kind later needs no migration:
      only a new `target_type`.

    `target_type` says which of those is in force rather than leaving readers to infer it
    from whichever column is non-null, so a future kind that populates nothing (or
    something new) stays legible.

    Exactly-one-target is enforced in `spoolman.database.tag`, not by a CHECK constraint:
    no migration in this tree uses one, and MySQL below 8.0.16 accepts and silently
    ignores them, so a constraint here would be real on three databases out of four --
    worse than a single enforced path. Same reasoning as `normalize_uid`.
    """

    __tablename__ = "tag"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # Which kind of thing this tag points at; see the class docstring. Values live in
    # spoolman.tags. A string rather than an enum for the same reason `format` is one:
    # new kinds should not need a schema migration on four databases.
    target_type: Mapped[str] = mapped_column(String(16))
    spool_id: Mapped[int | None] = mapped_column(ForeignKey("spool.id"), index=True)
    spool: Mapped["Spool | None"] = relationship(back_populates="tags")
    filament_id: Mapped[int | None] = mapped_column(
        ForeignKey("filament.id", ondelete="CASCADE"),
        index=True,
    )
    filament: Mapped["Filament | None"] = relationship(back_populates="tags")
    # For target kinds addressed by value rather than by row -- a location name. Sized to
    # match Spool.location, which is what it would hold.
    target_value: Mapped[str | None] = mapped_column(String(64))
    # Free-ish string (openprinttag, ntag, bambu, ...) rather than an enum: informational
    # in phase 1, and new tag types appear faster than migrations should.
    format: Mapped[str | None] = mapped_column(String(32))
    added: Mapped[datetime] = mapped_column()


class Stocktake(Base):
    """A stocktake: checking that the spools the database lists are where it says they are.

    A stocktake covers either some locations or all of them. When it is started, every
    spool it covers gets a row in `stocktake_item` with what the database expected at that
    moment, so the counted values can be compared against that snapshot even if the spool
    changes while the stocktake is open. Items are added for spools found that the snapshot
    did not expect (found here, but listed elsewhere).

    `locations` is a JSON array of location names, or null for every location. Locations are
    strings on a spool rather than rows (see `LocationField`), so there is nothing to point a
    foreign key at; the empty string stands for spools without a location.

    `status` is a string rather than an enum, for the same reason as `Tag.target_type`:
    open, finished or cancelled. See `spoolman.database.stocktake`.
    """

    __tablename__ = "stocktake"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created: Mapped[datetime] = mapped_column()
    finished: Mapped[datetime | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), index=True)
    locations: Mapped[str | None] = mapped_column(Text(), comment="JSON array of location names. Null for all.")
    comment: Mapped[str | None] = mapped_column(String(1024))
    weight_tolerance: Mapped[float] = mapped_column(comment="Allowed weight deviation in grams.")
    created_by: Mapped[str | None] = mapped_column(String(64))
    finished_by: Mapped[str | None] = mapped_column(String(64))
    items: Mapped[list["StocktakeItem"]] = relationship(
        back_populates="stocktake",
        cascade="save-update, merge, delete, delete-orphan",
        lazy="selectin",
        order_by="StocktakeItem.id",
    )


class StocktakeItem(Base):
    """One spool in a stocktake: what was expected of it, and what was counted.

    The `expected_*` columns are a snapshot taken when the stocktake started (or when an
    unexpected spool was counted), so a finished stocktake still reports what it found even
    after the spool has changed or been deleted. That is also why `spool_id` is nullable and
    set to null rather than cascading when the spool is deleted, and why the spool's label is
    copied rather than joined.
    """

    __tablename__ = "stocktake_item"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    stocktake_id: Mapped[int] = mapped_column(ForeignKey("stocktake.id", ondelete="CASCADE"), index=True)
    stocktake: Mapped["Stocktake"] = relationship(back_populates="items")
    spool_id: Mapped[int | None] = mapped_column(ForeignKey("spool.id", ondelete="SET NULL"), index=True)
    spool_label: Mapped[str | None] = mapped_column(String(256))
    expected: Mapped[bool] = mapped_column(comment="Whether the spool was in the stocktake's snapshot.")
    expected_location: Mapped[str | None] = mapped_column(String(64))
    expected_weight: Mapped[float | None] = mapped_column(comment="Remaining filament weight, grams.")
    expected_value: Mapped[float | None] = mapped_column(comment="Value of the remaining filament.")
    status: Mapped[str] = mapped_column(String(16), comment="pending, found or missing.")
    counted: Mapped[datetime | None] = mapped_column()
    counted_by: Mapped[str | None] = mapped_column(String(64))
    found_location: Mapped[str | None] = mapped_column(String(64))
    measured_gross_weight: Mapped[float | None] = mapped_column(comment="Spool and filament, as weighed.")
    measured_weight: Mapped[float | None] = mapped_column(comment="Remaining filament derived from the gross weight.")
    condition: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(String(1024))
    action: Mapped[str | None] = mapped_column(String(32), comment="Location correction chosen for this item.")
    apply_weight: Mapped[bool | None] = mapped_column(comment="Whether to apply the measured weight.")
    applied: Mapped[str | None] = mapped_column(String(128), comment="Corrections applied when finished.")


# The authentication tables below are all prefixed `auth_`, because `user` and `session`
# are reserved words in PostgreSQL and MySQL and quoting them at every call site is a
# footgun not worth taking.
#
# None of them declare a relationship(). Auth lookups are single-row queries by an
# indexed column, so there is nothing to eager-load; a `sessions` collection on AuthUser
# would fetch every session row on every login for no benefit, and lazy-loading one
# under asyncio raises MissingGreenlet. Related rows are queried and deleted explicitly.
#
# Enum-valued columns are stored as String, matching `multi_color_direction` above --
# there is not one sa.Enum in this schema, and adding one would create a native
# PostgreSQL type and a MySQL ENUM(...) with three different ALTER dialects.
#
# Multi-tenancy seam (see AUTHENTICATION_PLAN.md): every table uses an integer surrogate
# primary key so a tenant_id foreign key is a pure add-column later. Uniqueness is
# enforced by unique *indexes* rather than named UNIQUE constraints, so
# `auth_user.username` can become a composite (tenant_id, username) index without having
# to drop a constraint whose generated name differs per dialect. `auth_api_key.prefix`
# stays globally unique even then: it is a lookup key, not a name.


class AuthUser(Base):
    """A user account. Used from phase 1."""

    __tablename__ = "auth_user"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), index=True, unique=True, comment="Stored lowercased.")
    display_name: Mapped[str | None] = mapped_column(String(128))
    email: Mapped[str | None] = mapped_column(String(256), comment="Used for OIDC matching only, never delivery.")
    password_hash: Mapped[str | None] = mapped_column(Text(), comment="Null for OIDC- or certificate-only accounts.")
    level: Mapped[str] = mapped_column(String(16), comment="read, edit or manage. See spoolman.auth.levels.")
    is_admin: Mapped[bool] = mapped_column()
    is_owner: Mapped[bool] = mapped_column()
    is_active: Mapped[bool] = mapped_column()
    must_change_password: Mapped[bool] = mapped_column()
    totp_secret: Mapped[str | None] = mapped_column(Text(), comment="Fernet-encrypted. Phase 4.")
    totp_enabled: Mapped[bool] = mapped_column()
    oidc_issuer: Mapped[str | None] = mapped_column(String(256), comment="Phase 3.")
    oidc_subject: Mapped[str | None] = mapped_column(String(256), comment="Phase 3.")
    failed_logins: Mapped[int] = mapped_column()
    locked_until: Mapped[datetime | None] = mapped_column()
    registered: Mapped[datetime] = mapped_column()
    last_login: Mapped[datetime | None] = mapped_column()


class AuthSession(Base):
    """A server-side login session. Used from phase 1.

    Sessions are opaque random tokens stored as their SHA-256 digest rather than JWTs,
    so that they can be listed and revoked.
    """

    __tablename__ = "auth_session"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), index=True, unique=True, comment="SHA-256 hex of the token.")
    created: Mapped[datetime] = mapped_column()
    expires: Mapped[datetime] = mapped_column()
    last_seen: Mapped[datetime] = mapped_column()
    remember: Mapped[bool] = mapped_column()
    user_agent: Mapped[str | None] = mapped_column(String(256))
    ip: Mapped[str | None] = mapped_column(String(64))


class AuthApiKey(Base):
    """A machine credential. Table created in phase 1, used from phase 2."""

    __tablename__ = "auth_api_key"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    level: Mapped[str] = mapped_column(String(16))
    prefix: Mapped[str] = mapped_column(String(16), index=True, unique=True, comment="Indexes the row at lookup.")
    key_hash: Mapped[str] = mapped_column(Text())
    created: Mapped[datetime] = mapped_column()
    expires: Mapped[datetime | None] = mapped_column()
    last_used: Mapped[datetime | None] = mapped_column()
    revoked: Mapped[bool] = mapped_column()
    edit_workflows: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        comment="Whether the key may edit workflows, if its owner is an administrator.",
    )
    edit_sensors: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
        comment="Whether the key may set up sensors, if its owner is an administrator.",
    )


class AuthAuditLog(Base):
    """An audit trail entry. Table created in phase 1, used from phase 2."""

    __tablename__ = "auth_audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    date: Mapped[datetime] = mapped_column(index=True)
    event: Mapped[str] = mapped_column(String(64))
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("auth_user.id"))
    actor_kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[str | None] = mapped_column(String(128))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(256))
    detail: Mapped[str | None] = mapped_column(Text(), comment="JSON object.")


class AuthCertificate(Base):
    """An mTLS client certificate mapped to a user. Table created in phase 1, used from phase 5."""

    __tablename__ = "auth_certificate"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("auth_user.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    fingerprint_sha256: Mapped[str] = mapped_column(
        String(95),
        index=True,
        unique=True,
        comment="Colon-separated uppercase hex, 95 chars.",
    )
    subject_dn: Mapped[str] = mapped_column(String(512))
    created: Mapped[datetime] = mapped_column()
    last_used: Mapped[datetime | None] = mapped_column()


class IdempotencyRecord(Base):
    """The stored answer to a request sent with an ``Idempotency-Key`` header.

    A client that does not know whether its request arrived (a phone losing its connection
    mid-request, Moonraker retrying) sends it again with the same key and gets the first
    answer back instead of booking the consumption twice. See spoolman.idempotency.

    `status_code` is null while the first request is still running, which is what tells a
    concurrent duplicate to back off rather than run as well.
    """

    __tablename__ = "idempotency_record"
    __table_args__ = (Index("ix_idempotency_record_scope_key", "scope", "key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    scope: Mapped[str] = mapped_column(String(64), comment="Whose key: user:<id>, apikey:<id> or anonymous.")
    key: Mapped[str] = mapped_column(String(128))
    endpoint: Mapped[str] = mapped_column(String(256), comment="Method and path the key was used with.")
    request_hash: Mapped[str] = mapped_column(String(64), comment="SHA-256 of the request body.")
    status_code: Mapped[int | None] = mapped_column()
    response: Mapped[str | None] = mapped_column(Text())
    created: Mapped[datetime] = mapped_column(index=True)


class SpoolEvent(Base):
    """One entry in a spool's history: a change to the spool, who made it and where it came from.

    Kept apart from the audit log on purpose: that one records security events and says so
    (spoolman.auth.audit). This is the domain history the web client and the FiloQ app show and
    the statistics are computed from. See spoolman.database.spool_event for what is recorded.

    `spool_id` is set to null when the spool is deleted, so a history row never points at a
    later spool that SQLite may give the same id; `spool_label` keeps it readable. `filament_id`
    is a snapshot without a foreign key, so deleting a filament later does not fail on it.

    Consumption reported in quick succession (Moonraker reports every few seconds while
    printing) is merged into one row: `date` is when it began, `date_end` when it was last
    extended and `merged_count` how many reports it holds.
    """

    __tablename__ = "spool_event"
    __table_args__ = (Index("ix_spool_event_spool_id_date", "spool_id", "date"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    date: Mapped[datetime] = mapped_column(index=True)
    date_end: Mapped[datetime | None] = mapped_column()
    spool_id: Mapped[int | None] = mapped_column(ForeignKey("spool.id", ondelete="SET NULL"), index=True)
    spool_label: Mapped[str | None] = mapped_column(String(256))
    filament_id: Mapped[int | None] = mapped_column(index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    category: Mapped[str] = mapped_column(String(16), index=True)
    field: Mapped[str | None] = mapped_column(String(64))
    old_value: Mapped[str | None] = mapped_column(Text(), comment="JSON.")
    new_value: Mapped[str | None] = mapped_column(Text(), comment="JSON.")
    weight_delta: Mapped[float | None] = mapped_column(comment="Change of the remaining filament weight, grams.")
    consumed: Mapped[float | None] = mapped_column(comment="Filament consumed, grams. Only for consumption.")
    cost: Mapped[float | None] = mapped_column(comment="Value of the consumed filament.")
    currency: Mapped[str | None] = mapped_column(String(8))
    remaining_weight: Mapped[float | None] = mapped_column(comment="Remaining filament after the event, grams.")
    location: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(32), index=True)
    actor_kind: Mapped[str | None] = mapped_column(String(16))
    actor_user_id: Mapped[int | None] = mapped_column()
    actor_name: Mapped[str | None] = mapped_column(String(64))
    client: Mapped[str | None] = mapped_column(String(128))
    printer: Mapped[str | None] = mapped_column(String(64), index=True)
    job: Mapped[str | None] = mapped_column(String(128))
    comment: Mapped[str | None] = mapped_column(String(1024))
    batch_id: Mapped[str | None] = mapped_column(String(32), index=True)
    request_id: Mapped[str | None] = mapped_column(String(64))
    merged_count: Mapped[int] = mapped_column(default=1)


# Notifications. See spoolman.notifications.


class Notification(Base):
    """Something worth telling the user: a condition (a spool running low) or an event (a backup).

    Conditions carry a `dedup_key` and stay `active` while they hold, so the same condition is
    reported once and again only after it cleared in between. Events are not active.
    `title` and `message` are rendered in the notification language at creation, for clients
    that do not localise; `event_type` and `data` let clients render their own text.
    """

    __tablename__ = "notification"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created: Mapped[datetime] = mapped_column(index=True)
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16), comment="info, warning or error.")
    title: Mapped[str] = mapped_column(String(256))
    message: Mapped[str] = mapped_column(Text())
    dedup_key: Mapped[str] = mapped_column(String(256), index=True)
    active: Mapped[bool] = mapped_column(index=True, comment="Whether the condition still holds.")
    resolved: Mapped[datetime | None] = mapped_column()
    entity_type: Mapped[str | None] = mapped_column(String(16))
    entity_id: Mapped[int | None] = mapped_column()
    data: Mapped[str | None] = mapped_column(Text(), comment="JSON object with the message parameters.")


class NotificationRead(Base):
    """That a user has read a notification. User 0 is everyone, when sign-in is switched off."""

    __tablename__ = "notification_read"

    notification_id: Mapped[int] = mapped_column(
        ForeignKey("notification.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(primary_key=True, index=True)
    read_at: Mapped[datetime] = mapped_column()


class NotificationChannel(Base):
    """Where notifications are sent besides the web client: a webhook, ntfy, email, ...

    `config` holds what may be shown (a server URL, a topic, a chat id); `secret` holds
    credentials encrypted with spoolman.secretbox and is never returned by the API.
    """

    __tablename__ = "notification_channel"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column()
    config: Mapped[str] = mapped_column(Text(), comment="JSON object, no secrets.")
    secret: Mapped[str | None] = mapped_column(Text(), comment="Encrypted JSON object.")
    events: Mapped[str | None] = mapped_column(Text(), comment="JSON array of event types. Null for all.")
    min_severity: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16), comment="instant or digest.")
    digest_hour: Mapped[int] = mapped_column(comment="Local hour the daily digest is sent at.")
    last_digest: Mapped[datetime | None] = mapped_column()
    created: Mapped[datetime] = mapped_column()
    last_success: Mapped[datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(512))
    last_error_at: Mapped[datetime | None] = mapped_column()


class NotificationDelivery(Base):
    """One notification sent, or to be sent, to one channel, with its attempts."""

    __tablename__ = "notification_delivery"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    notification_id: Mapped[int] = mapped_column(ForeignKey("notification.id", ondelete="CASCADE"), index=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("notification_channel.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True, comment="pending, digest, sent, failed or skipped.")
    attempts: Mapped[int] = mapped_column()
    next_attempt: Mapped[datetime | None] = mapped_column(index=True)
    last_error: Mapped[str | None] = mapped_column(String(512))
    created: Mapped[datetime] = mapped_column()
    sent: Mapped[datetime | None] = mapped_column()


class NotificationThreshold(Base):
    """A "nearly empty" threshold for one spool, one filament or one material.

    A spool's threshold is its own, else its filament's, else its material's, else the
    `low_spool_threshold` setting. Materials are matched case-insensitively and stored lowercase.
    """

    __tablename__ = "notification_threshold"
    __table_args__ = (Index("ix_notification_threshold_scope_key", "scope", "scope_key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    scope: Mapped[str] = mapped_column(String(16), comment="spool, filament or material.")
    scope_key: Mapped[str] = mapped_column(String(64))
    low_weight: Mapped[float] = mapped_column(comment="Grams.")


class NotificationPreference(Base):
    """A user's own notification settings. User 0 is everyone, when sign-in is switched off."""

    __tablename__ = "notification_preference"

    user_id: Mapped[int] = mapped_column(primary_key=True)
    muted_events: Mapped[str] = mapped_column(Text(), comment="JSON array of event types the user does not see.")
    updated: Mapped[datetime] = mapped_column()


class ImportBatch(Base):
    """One executed CSV import, kept so it can be reviewed and reverted.

    `batch_key` is the batch id its spool history events carry. `event_mark` is the highest
    spool history event id right after the import: a spool with a later event was changed
    since, and the import can then no longer be reverted without losing that change.
    """

    __tablename__ = "import_batch"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created: Mapped[datetime] = mapped_column(index=True)
    entity: Mapped[str] = mapped_column(String(16), comment="vendor, filament, spool or location.")
    filename: Mapped[str | None] = mapped_column(String(256))
    batch_key: Mapped[str] = mapped_column(String(32), index=True)
    actor_user_id: Mapped[int | None] = mapped_column()
    actor_name: Mapped[str | None] = mapped_column(String(128))
    options: Mapped[str] = mapped_column(Text(), comment="JSON: the options and the column mapping used.")
    summary: Mapped[str] = mapped_column(Text(), comment="JSON: counts by action and entity.")
    event_mark: Mapped[int | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), comment="applied or reverted.")
    reverted: Mapped[datetime | None] = mapped_column()


class ImportItem(Base):
    """One object an import created or changed, with what is needed to undo it."""

    __tablename__ = "import_item"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batch.id", ondelete="CASCADE"), index=True)
    entity: Mapped[str] = mapped_column(String(16))
    entity_key: Mapped[str] = mapped_column(String(64), comment="The id, or the name of a location.")
    action: Mapped[str] = mapped_column(String(16), comment="created or updated.")
    line: Mapped[int | None] = mapped_column(comment="The CSV line, for created and updated rows.")
    before: Mapped[str | None] = mapped_column(Text(), comment="JSON: changed fields before the import.")
    after: Mapped[str | None] = mapped_column(Text(), comment="JSON: the same fields after the import.")


class BackupRecord(Base):
    """One backup archive (spoolman.backup): made here, uploaded, or taken before a restore.

    Neither this table nor backup_config is part of a backup, and a restore leaves both alone:
    they describe this instance's backups, not its data, so restoring an older backup does not
    forget the newer ones.
    """

    __tablename__ = "backup_record"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created: Mapped[datetime] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(16), comment="manual, scheduled, pre_restore or uploaded.")
    status: Mapped[str] = mapped_column(String(16), comment="running, success or failed.")
    filename: Mapped[str | None] = mapped_column(String(128))
    size: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    encrypted: Mapped[bool] = mapped_column()
    app_version: Mapped[str | None] = mapped_column(String(32))
    schema_revision: Mapped[str | None] = mapped_column(String(32))
    counts: Mapped[str | None] = mapped_column(Text(), comment="JSON: rows per table.")
    targets: Mapped[str | None] = mapped_column(Text(), comment="JSON: target name to 'ok' or the error.")
    error: Mapped[str | None] = mapped_column(String(1024))
    note: Mapped[str | None] = mapped_column(String(256))
    local: Mapped[bool] = mapped_column(comment="Whether the file is in the local backup folder.")


class BackupConfig(Base):
    """The backup schedule, retention and targets. One row, id 1. Credentials encrypted."""

    __tablename__ = "backup_config"

    id: Mapped[int] = mapped_column(primary_key=True)
    config: Mapped[str] = mapped_column(Text(), comment="JSON, no secrets.")
    secret: Mapped[str | None] = mapped_column(Text(), comment="Encrypted JSON: passphrase and target credentials.")
    updated: Mapped[datetime] = mapped_column()


# Workflows. See spoolman.workflows.


class Workflow(Base):
    """An automation: when something happens (triggers), if conditions hold, do something (actions).

    `definition` is the versioned JSON document the editors in the web client and the FiloQ app
    write (see spoolman.workflows.definition). `revision` goes up with every change, so a client
    saving an old copy is refused instead of silently overwriting someone else's change.
    `enabled_since` is when it was last switched on: events and due dates from before then never
    run it, so switching a workflow on does not work through the past.
    """

    __tablename__ = "workflow"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(String(1024))
    icon: Mapped[str | None] = mapped_column(String(32))
    color: Mapped[str | None] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(index=True)
    enabled_since: Mapped[datetime | None] = mapped_column()
    definition: Mapped[str] = mapped_column(Text(), comment="JSON workflow definition, no secrets.")
    format_version: Mapped[int] = mapped_column()
    revision: Mapped[int] = mapped_column()
    trigger_types: Mapped[str] = mapped_column(String(512), comment="Comma-separated trigger types, for matching.")
    issues: Mapped[str | None] = mapped_column(Text(), comment="JSON array of validation problems, null if none.")
    created: Mapped[datetime] = mapped_column()
    updated: Mapped[datetime] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    last_run: Mapped[datetime | None] = mapped_column()
    last_status: Mapped[str | None] = mapped_column(String(16))
    run_count: Mapped[int] = mapped_column(default=0)


class WorkflowEvent(Base):
    """Something that happened that a workflow may react to: the transactional outbox.

    Written in the same transaction as the change it describes (spoolman.workflows.capture), so
    a change that was committed always has its event, even if the server stops right after the
    commit; the dispatcher picks up whatever is still pending when it starts again. Events from
    a workflow's own changes carry the chain they belong to, which is how loops are stopped.
    """

    __tablename__ = "workflow_event"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created: Mapped[datetime] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(48), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(16))
    entity_id: Mapped[int | None] = mapped_column(index=True)
    data: Mapped[str] = mapped_column(Text(), comment="JSON: changes, snapshots and event details.")
    source: Mapped[str | None] = mapped_column(String(32))
    chain: Mapped[str | None] = mapped_column(Text(), comment="JSON: workflow ids and depth of the causing chain.")
    status: Mapped[str] = mapped_column(String(16), index=True, comment="pending or done.")
    processed: Mapped[datetime | None] = mapped_column()


class WorkflowExecution(Base):
    """One run of a workflow, with every step it took.

    `dedup_key` is unique: the same workflow never runs twice for the same event or the same
    due date, however often the event is delivered, the server restarts or devices reconnect.
    A run that waits (a delay step, a delayed trigger) keeps what it needs to continue in
    `state` and is picked up again at `resume_at`, also after a restart.
    """

    __tablename__ = "workflow_execution"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    workflow_id: Mapped[int | None] = mapped_column(ForeignKey("workflow.id", ondelete="SET NULL"), index=True)
    workflow_name: Mapped[str] = mapped_column(String(128))
    workflow_revision: Mapped[int] = mapped_column()
    dedup_key: Mapped[str] = mapped_column(String(191), unique=True)
    event_id: Mapped[int | None] = mapped_column(index=True)
    trigger_type: Mapped[str] = mapped_column(String(48))
    source: Mapped[str | None] = mapped_column(String(32))
    entity_type: Mapped[str | None] = mapped_column(String(16))
    entity_id: Mapped[int | None] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(
        String(16),
        index=True,
        comment="pending, scheduled, running, success, partial, skipped, failed or cancelled.",
    )
    created: Mapped[datetime] = mapped_column(index=True)
    started: Mapped[datetime | None] = mapped_column()
    finished: Mapped[datetime | None] = mapped_column()
    duration_ms: Mapped[int | None] = mapped_column()
    resume_at: Mapped[datetime | None] = mapped_column(index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    steps: Mapped[str | None] = mapped_column(Text(), comment="JSON array: the execution log, size-limited.")
    state: Mapped[str | None] = mapped_column(Text(), comment="JSON: what a waiting run needs to continue.")
    summary: Mapped[str | None] = mapped_column(String(512))
    error: Mapped[str | None] = mapped_column(String(1024))


class WorkflowFire(Base):
    """A time trigger that has fired, so it never fires twice for the same moment or due date.

    For a schedule the key is the scheduled moment; for a date-field trigger it is the record
    and the date it was due for, so changing the date arms the reminder again.
    """

    __tablename__ = "workflow_fire"
    __table_args__ = (Index("ix_workflow_fire_key", "workflow_id", "trigger_id", "fire_key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflow.id", ondelete="CASCADE"), index=True)
    trigger_id: Mapped[str] = mapped_column(String(32))
    fire_key: Mapped[str] = mapped_column(String(128))
    fired: Mapped[datetime] = mapped_column()


class WorkflowCredential(Base):
    """Credentials an HTTP step can use, referenced by id so they never appear in a definition.

    `allowed_hosts` binds them to the hosts they are meant for: a step whose URL points anywhere
    else is refused, so a template or an edited URL cannot send them to a stranger.
    """

    __tablename__ = "workflow_credential"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), comment="basic, bearer, api_key or headers.")
    config: Mapped[str] = mapped_column(Text(), comment="JSON, no secrets: the header name of an API key.")
    secret: Mapped[str | None] = mapped_column(Text(), comment="Encrypted JSON object.")
    allowed_hosts: Mapped[str] = mapped_column(Text(), comment="JSON array of host names.")
    created: Mapped[datetime] = mapped_column()
    updated: Mapped[datetime] = mapped_column()


class WorkflowWebhook(Base):
    """An incoming webhook: a URL other systems call to start workflows.

    Only the SHA-256 of the token is stored; the token is shown once, when it is created or
    renewed.
    """

    __tablename__ = "workflow_webhook"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column()
    token_hash: Mapped[str] = mapped_column(String(64))
    rate_limit: Mapped[int] = mapped_column(comment="Calls allowed per minute.")
    sample: Mapped[str | None] = mapped_column(Text(), comment="JSON example payload for the editor.")
    created: Mapped[datetime] = mapped_column()
    last_call: Mapped[datetime | None] = mapped_column()
    last_status: Mapped[str | None] = mapped_column(String(64))
    call_count: Mapped[int] = mapped_column(default=0)


class WorkflowTemplate(Base):
    """A workflow saved as a template by an administrator. Built-in templates are in code."""

    __tablename__ = "workflow_template"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(String(1024))
    category: Mapped[str] = mapped_column(String(32))
    icon: Mapped[str | None] = mapped_column(String(32))
    color: Mapped[str | None] = mapped_column(String(16))
    definition: Mapped[str] = mapped_column(Text())
    created: Mapped[datetime] = mapped_column()


class SensorSource(Base):
    """Where climate readings come from: a Home Assistant instance or any HTTP/JSON endpoint.

    `config` holds what may be shown (the URL, header names); `secret` holds the Home Assistant
    token and header values, encrypted with spoolman.secretbox and never returned by the API.
    """

    __tablename__ = "sensor_source"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), comment="home_assistant or http.")
    config: Mapped[str] = mapped_column(Text(), comment="JSON object, no secrets.")
    secret: Mapped[str | None] = mapped_column(Text(), comment="Encrypted JSON object.")
    created: Mapped[datetime] = mapped_column()
    last_success: Mapped[datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(512))
    last_error_at: Mapped[datetime | None] = mapped_column()


class SensorBinding(Base):
    """Sensors of one source assigned to a location or to a single spool.

    A location is addressed by its stable id (`location_id.id`), so the binding survives a
    rename. Its values are written to every active spool stored there and to the location's
    extra fields. A spool binding wins over its location's binding, per value.
    """

    __tablename__ = "sensor_binding"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sensor_source.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location_id.id", ondelete="CASCADE"), index=True)
    spool_id: Mapped[int | None] = mapped_column(ForeignKey("spool.id", ondelete="CASCADE"), index=True)
    humidity: Mapped[str | None] = mapped_column(Text(), comment="JSON: entity, path, fahrenheit.")
    temperature: Mapped[str | None] = mapped_column(Text(), comment="JSON: entity, path, fahrenheit.")
    max_humidity: Mapped[float | None] = mapped_column(comment="Percent. Null for the general limit.")
    created: Mapped[datetime] = mapped_column()
    last_humidity: Mapped[float | None] = mapped_column()
    last_temperature: Mapped[float | None] = mapped_column()
    last_read: Mapped[datetime | None] = mapped_column(comment="When a value was last read.")
    last_error: Mapped[str | None] = mapped_column(String(512))
    last_error_at: Mapped[datetime | None] = mapped_column()
    last_stored: Mapped[datetime | None] = mapped_column(comment="When a reading was last kept in the history.")


class SensorReading(Base):
    """One point of a binding's climate history. Kept at most every few minutes, then pruned."""

    __tablename__ = "sensor_reading"
    __table_args__ = (Index("ix_sensor_reading_binding_at", "binding_id", "at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    binding_id: Mapped[int] = mapped_column(ForeignKey("sensor_binding.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(index=True)
    humidity: Mapped[float | None] = mapped_column()
    temperature: Mapped[float | None] = mapped_column()
