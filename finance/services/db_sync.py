"""
Sync the whole SQLite database with one value in a Cloudflare Workers KV namespace.

One button decides the direction itself:

- only this device changed since the last sync -> push (upload this database);
- only the cloud copy changed -> pull (replace this database, after a local backup);
- both changed -> conflict, the user picks which side wins (whole file, no merging).

"Changed" is judged on a *fingerprint* of the data you enter (items without their
fetched prices, saved totals, saved plans), not on the file bytes: sessions, scheduler
runs and the 6-hourly price updates rewrite the file constantly, and would otherwise make
every sync a conflict. The fingerprint travels with the upload as KV metadata, so two
devices holding the same data are recognised as in sync even on their first sync.

KV rather than R2 because KV is part of the free Workers plan with no payment method on
file; R2 needs a card even for its free tier. KV is eventually consistent: a push can
take up to ~60 s to be visible to another device. One value is limited to 25 MiB.

Config (including the API token) and sync state live in ``<DATA_DIR>/sync.json``,
outside the database, so a pull can't overwrite them.
"""
import datetime
import hashlib
import json
import os
import uuid
from urllib.parse import quote

import requests
from django.conf import settings
from django.db import connection

TIMEOUT = 60
KEEP_BACKUPS = 5
MAX_VALUE_BYTES = 25 * 1024 * 1024  # KV's per-value limit

# What counts as "your data" for change detection. Columns listed per table are left out.
FINGERPRINT_TABLES = {
    "finance_item": {"last_price"},
    "finance_total_snapshot": set(),
    "finance_saved_plan": set(),
}

CONFIG_FIELDS = ("account_id", "namespace_id", "api_token", "object_key", "device_name")
SECRET_FIELD = "api_token"

CF_API = "https://api.cloudflare.com/client/v4"
DEFAULT_NAMESPACE = "insight-sync"
# Cloudflare's token-creation page, pre-filled (documented "API token template URL"):
# KV edit to create the namespace and read/write the value, account read to find the account.
TOKEN_TEMPLATE_URL = (
    "https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys="
    + quote(json.dumps([
        {"key": "workers_kv_storage", "type": "edit"},
        {"key": "account_settings", "type": "read"},
    ], separators=(",", ":")), safe="")
    + "&accountId=*&zoneId=all&name=" + quote("Insight sync")
)


class SyncError(Exception):
    pass


# --- config / state -------------------------------------------------------------------

def _config_path():
    return os.path.join(settings.DATA_DIR, "sync.json")


def load_config():
    try:
        with open(_config_path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_config(config):
    path = _config_path()
    tmp = path + ".tmp"
    # The file holds the API token: owner-only.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(config, f, indent=2)
    os.replace(tmp, path)


def is_configured(config=None):
    config = config if config is not None else load_config()
    return all(config.get(k) for k in ("account_id", "namespace_id", "api_token"))


# --- Cloudflare REST API ----------------------------------------------------------------

def _call(method, path, token, **kwargs):
    try:
        return requests.request(method, CF_API + path, timeout=TIMEOUT,
                                headers={"Authorization": f"Bearer {token}"}, **kwargs)
    except requests.RequestException as exc:
        raise SyncError(f"Couldn't reach Cloudflare: {exc}") from exc


def _fail(resp):
    try:
        body = resp.json()
    except ValueError:
        body = {}
    errors = body.get("errors") or [{"code": resp.status_code, "message": resp.reason}]
    if resp.status_code in (401, 403):
        raise SyncError(
            "Cloudflare refused the token. Create it with the “Open Cloudflare” button "
            "so it gets the right permissions, and paste the whole token."
        )
    raise SyncError("Cloudflare: " + "; ".join(f"{e.get('message')} ({e.get('code')})" for e in errors))


def _cf(method, path, token, missing_ok=False, **kwargs):
    """Call a JSON endpoint; return ``result`` (None for a 404 when ``missing_ok``)."""
    resp = _call(method, path, token, **kwargs)
    if missing_ok and resp.status_code == 404:
        return None
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code >= 300 or not body.get("success", False):
        _fail(resp)
    return body.get("result")


def _key_path(config, what):
    """``what`` is "values" (the file) or "metadata" (its fingerprint/device/version)."""
    key = config.get("object_key") or "insight.sqlite3"
    return (f"/accounts/{config['account_id']}/storage/kv/namespaces/{config['namespace_id']}"
            f"/{what}/{quote(key, safe='')}")


def remote_head(config):
    """Info about the cloud copy (its metadata), or None if there isn't one yet."""
    meta = _cf("GET", _key_path(config, "metadata"), config["api_token"], missing_ok=True)
    if meta is None:
        return None
    return {
        "version": meta.get("version", ""),
        "fingerprint": meta.get("fingerprint", ""),
        "device": meta.get("device", ""),
        "pushed_at": meta.get("pushed_at", ""),
        "size": meta.get("size", 0),
    }


# --- one-paste setup from a Cloudflare API token ---------------------------------------

def _find_namespace(account_id, token, title):
    page = 1
    while True:
        found = _cf("GET", f"/accounts/{account_id}/storage/kv/namespaces?per_page=100&page={page}", token) or []
        for ns in found:
            if ns.get("title") == title:
                return ns["id"]
        if len(found) < 100:
            return None
        page += 1


def connect_with_token(token, device_name=""):
    """
    Turn one Cloudflare API token into a full sync config: find the account and make sure
    the KV namespace exists. The token is kept in sync.json, since KV is only reachable
    through the REST API with it.
    """
    token = token.strip()
    if not token:
        raise SyncError("Paste the token first.")
    accounts = _cf("GET", "/accounts?per_page=50", token) or []
    if not accounts:
        raise SyncError("That token can't see any Cloudflare account.")

    # Prefer an account that already has the namespace (e.g. set up from another device).
    account, namespace_id = accounts[0], None
    for a in accounts:
        namespace_id = _find_namespace(a["id"], token, DEFAULT_NAMESPACE)
        if namespace_id:
            account = a
            break
    if not namespace_id:
        created = _cf("POST", f"/accounts/{account['id']}/storage/kv/namespaces", token,
                      json={"title": DEFAULT_NAMESPACE})
        namespace_id = created["id"]

    config = load_config()
    new = dict(config)
    if (config.get("account_id"), config.get("namespace_id")) != (account["id"], namespace_id):
        new.pop("state", None)  # a different place: the last sync says nothing about it
    for stale in ("bucket", "access_key_id", "secret_access_key"):  # left over from R2
        new.pop(stale, None)
    new.update({
        "account_id": account["id"],
        "account_name": account.get("name", ""),
        "namespace_id": namespace_id,
        "api_token": token,
    })
    if device_name:
        new["device_name"] = device_name
    remote_head(new)  # proves the token can read the namespace
    save_config(new)
    return new


# --- local database -------------------------------------------------------------------

def fingerprint():
    """Hash of the user-entered data (see FINGERPRINT_TABLES)."""
    h = hashlib.sha256()
    with connection.cursor() as cur:
        existing = set(connection.introspection.table_names(cur))
        for table, skip in FINGERPRINT_TABLES.items():
            if table not in existing:
                continue
            cur.execute(f'SELECT * FROM "{table}" ORDER BY id')
            cols = [c[0] for c in cur.description]
            keep = [i for i, c in enumerate(cols) if c not in skip]
            h.update(table.encode())
            for row in cur.fetchall():
                h.update(repr([row[i] for i in keep]).encode())
    return h.hexdigest()


def _has_local_data():
    with connection.cursor() as cur:
        existing = set(connection.introspection.table_names(cur))
        for table in FINGERPRINT_TABLES:
            if table in existing:
                cur.execute(f'SELECT 1 FROM "{table}" LIMIT 1')
                if cur.fetchone():
                    return True
    return False


def _backup(data):
    folder = os.path.join(settings.DATA_DIR, "sync-backups")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(folder, f"before-pull-{stamp}.sqlite3"), "wb") as f:
        f.write(data)
    old = sorted(n for n in os.listdir(folder) if n.startswith("before-pull-"))
    for name in old[:-KEEP_BACKUPS]:
        os.remove(os.path.join(folder, name))


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _record(config, fp, version):
    config["state"] = {"fingerprint": fp, "version": version, "synced_at": _now_iso()}
    save_config(config)


# --- sync -------------------------------------------------------------------------------

def push(config):
    from insightapp import database

    fp = fingerprint()
    data = database.snapshot()
    if len(data) > MAX_VALUE_BYTES:
        raise SyncError(f"The database is {len(data) / 2**20:.0f} MB; Workers KV holds at most 25 MB per file.")
    version = uuid.uuid4().hex
    meta = {
        "version": version,
        "fingerprint": fp,
        "device": config.get("device_name") or "unknown",
        "pushed_at": _now_iso(),
        "size": len(data),
    }
    _cf("PUT", _key_path(config, "values"), config["api_token"],
        files={"value": ("insight.sqlite3", data, "application/octet-stream")},
        data={"metadata": json.dumps(meta)})
    _record(config, fp, version)
    return {"action": "pushed", "size": len(data)}


def pull(config):
    from insightapp import database

    info = remote_head(config)
    if info is None:
        raise SyncError("There's no cloud copy to pull yet.")
    resp = _call("GET", _key_path(config, "values"), config["api_token"])
    if resp.status_code >= 300:
        _fail(resp)
    _backup(database.snapshot())
    try:
        database.replace_with(resp.content)
    except ValueError as exc:
        raise SyncError(f"The cloud copy isn't usable: {exc}") from exc
    _record(config, fingerprint(), info["version"])
    return {"action": "pulled", "size": len(resp.content), "remote": info}


def sync(force=None):
    """
    Run one sync. ``force`` is ``"push"`` / ``"pull"`` to resolve a conflict.
    Returns a dict with ``action`` in pushed / pulled / in_sync / conflict.
    """
    config = load_config()
    if not is_configured(config):
        raise SyncError("Sync isn't set up yet.")
    if force == "push":
        return push(config)
    if force == "pull":
        return pull(config)

    remote = remote_head(config)
    if remote is None:
        return push(config)
    local_fp = fingerprint()
    if remote["fingerprint"] == local_fp:
        _record(config, local_fp, remote["version"])
        return {"action": "in_sync", "remote": remote}

    state = config.get("state") or {}
    if not state and not _has_local_data():
        # A fresh device with nothing entered yet: nothing to lose, just take the cloud copy.
        return pull(config)
    local_changed = state.get("fingerprint") != local_fp
    remote_changed = state.get("version") != remote["version"]
    if not local_changed and not remote_changed:
        # Same data as at the last sync on both sides; the fingerprints differ only because
        # e.g. a migration on pull touched a fingerprinted column.
        return {"action": "in_sync", "remote": remote}
    if local_changed and not remote_changed:
        return push(config)
    if remote_changed and not local_changed:
        return pull(config)
    return {"action": "conflict", "remote": remote, "last_sync": state.get("synced_at")}
