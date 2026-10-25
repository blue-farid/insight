"""
Android only: read and write a file the user picks with the system file picker
(Storage Access Framework). The app's WebView can't do <input type=file> or downloads,
so database import/export goes through these from the app menu instead.
"""
import asyncio

from android.app import Activity
from android.content import Intent
from java import jarray, jbyte
from java.io import ByteArrayOutputStream


def _pick(app, intent):
    """Start `intent` and resolve to the chosen Uri, or None if the user backed out."""
    future = asyncio.get_running_loop().create_future()

    def done(code, data):
        if not future.done():
            future.set_result(data.getData() if code == Activity.RESULT_OK and data else None)

    app._impl.start_activity(intent, on_complete=done)
    return future


async def open_file(app):
    """Let the user pick any file; return its bytes, or None if cancelled."""
    intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType("*/*")  # Telegram & co. hand .sqlite3 over as octet-stream
    uri = await _pick(app, intent)
    if uri is None:
        return None
    stream = app._impl.native.getContentResolver().openInputStream(uri)
    try:
        out = ByteArrayOutputStream()
        buf = jarray(jbyte)(64 * 1024)
        while (n := stream.read(buf)) >= 0:
            out.write(buf, 0, n)
        return bytes(out.toByteArray())
    finally:
        stream.close()


async def save_file(app, filename, data, mime="application/octet-stream"):
    """Let the user choose where to save `data`; return True if it was written."""
    intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
    intent.addCategory(Intent.CATEGORY_OPENABLE)
    intent.setType(mime)
    intent.putExtra(Intent.EXTRA_TITLE, filename)
    uri = await _pick(app, intent)
    if uri is None:
        return False
    stream = app._impl.native.getContentResolver().openOutputStream(uri, "wt")
    try:
        stream.write(jarray(jbyte)(data))
    finally:
        stream.close()
    return True
