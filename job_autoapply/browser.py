import collections.abc

from playwright import sync_api


class LazyBrowser:
    """One Chromium for the whole run, started on first use, because the server has little memory."""

    def __init__(
        self,
        start_playwright: collections.abc.Callable[[], sync_api.PlaywrightContextManager] = sync_api.sync_playwright,
        headless: bool = True,
        args: list[str] | None = None,
    ):
        self._headless = headless
        self._args = args or []
        self._start_playwright = start_playwright
        self._playwright: sync_api.Playwright | None = None
        self._browser: sync_api.Browser | None = None

    def launch(self) -> sync_api.Browser:
        """Return a connected browser; a crashed one is replaced and a failed start can be tried again."""
        if self._browser is not None and not self._browser.is_connected():
            self.close()
        if self._browser is None:
            try:
                self._playwright = self._start_playwright().start()
                self._browser = self._playwright.chromium.launch(headless=self._headless, args=self._args)
            except sync_api.Error:
                self.close()
                raise
        return self._browser

    def close(self) -> None:
        """Stop the browser and Playwright; each step may fail on a dead browser, so state is cleared first."""
        browser, playwright = self._browser, self._playwright
        self._browser = None
        self._playwright = None
        try:
            if browser is not None:
                browser.close()
        except sync_api.Error:
            pass
        finally:
            if playwright is not None:
                playwright.stop()
