import asyncio
import threading

import toga
from toga.platform import current_platform

from insightapp import database, server

IS_ANDROID = current_platform == "android"


class InsightApp(toga.App):
    def startup(self):
        self.webview = toga.WebView(on_navigation_starting=self._on_navigation)
        self.main_window = toga.MainWindow(title=self.formal_name)
        self.main_window.content = self.webview
        self.main_window.show()
        self.home_url = None

        if IS_ANDROID:
            # The WebView can't pick or save files there, so the database moves via the menu.
            self.commands.add(
                toga.Command(self.import_database, "Import database…", group=toga.Group.FILE),
                toga.Command(self.export_database, "Export database…", group=toga.Group.FILE),
            )

        data_dir = self.paths.data
        data_dir.mkdir(parents=True, exist_ok=True)
        # Migrating can take a moment on first launch; keep it off the UI thread.
        threading.Thread(target=self._start_server, args=(data_dir,), daemon=True).start()

    def _start_server(self, data_dir):
        port = server.start(data_dir)
        self.home_url = f"http://127.0.0.1:{port}/admin/finance/item/"
        self.loop.call_soon_threadsafe(setattr, self.webview, "url", self.home_url)

    def _on_navigation(self, widget, url, **kwargs):
        """Keep our own pages in the WebView; send any other site to the system browser."""
        if not url or url.startswith(("http://127.0.0.1", "about:", "data:")):
            return True
        if IS_ANDROID:
            from android.content import Intent
            from android.net import Uri

            self._impl.native.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        else:
            import webbrowser

            webbrowser.open(url)
        return False

    async def import_database(self, command, **kwargs):
        from insightapp import android_files

        ok = await self.main_window.dialog(toga.ConfirmDialog(
            "Import database",
            "Replace everything in this app with a database file you pick? "
            "Export first if you want to keep what's here.",
        ))
        if not ok:
            return
        data = await android_files.open_file(self)
        if data is None:
            return
        try:
            await asyncio.to_thread(database.replace_with, data)
        except Exception as exc:
            await self.main_window.dialog(toga.ErrorDialog("Import failed", str(exc)))
            return
        self.webview.url = self.home_url
        await self.main_window.dialog(toga.InfoDialog("Import database", "Done — your data is loaded."))

    async def export_database(self, command, **kwargs):
        from insightapp import android_files

        data = await asyncio.to_thread(database.snapshot)
        if await android_files.save_file(self, "insight.sqlite3", data):
            await self.main_window.dialog(toga.InfoDialog("Export database", "Saved."))


def main():
    return InsightApp("Insight", "com.insight.insightapp")
