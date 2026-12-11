import pytest
from playwright import sync_api

from job_autoapply import browser


class FakeBrowser:
    def __init__(self, connected: bool = True) -> None:
        self.connected = connected
        self.closed = False

    def is_connected(self) -> bool:
        return self.connected

    def close(self) -> None:
        self.closed = True


class FakeChromium:
    def __init__(self, launches: list[FakeBrowser | sync_api.Error]) -> None:
        self._launches = launches
        self.headless_values: list[bool] = []
        self.args_values: list[list[str]] = []

    def launch(self, headless: bool = True, args: list[str] | None = None) -> FakeBrowser:
        self.headless_values.append(headless)
        self.args_values.append(args)
        result = self._launches.pop(0)
        if isinstance(result, sync_api.Error):
            raise result
        return result


class FakePlaywright:
    def __init__(self, launches: list[FakeBrowser | sync_api.Error]) -> None:
        self.chromium = FakeChromium(launches=launches)
        self.stopped = False

    def start(self) -> 'FakePlaywright':
        return self

    def stop(self) -> None:
        self.stopped = True


class FakePlaywrightFactory:
    def __init__(self, launches: list[FakeBrowser | sync_api.Error]) -> None:
        self._launches = launches
        self.playwrights: list[FakePlaywright] = []

    def __call__(self) -> FakePlaywright:
        playwright = FakePlaywright(launches=self._launches)
        self.playwrights.append(playwright)
        return playwright


def test_failed_launch_is_tried_again_on_the_next_call():
    """Checks that one failed start does not leave a half-started state that breaks all later pages."""
    # given
    good_browser = FakeBrowser()
    factory = FakePlaywrightFactory(launches=[sync_api.Error('no chromium'), good_browser])
    lazy_browser = browser.LazyBrowser(start_playwright=factory)

    # when
    with pytest.raises(sync_api.Error):
        lazy_browser.launch()
    actual = lazy_browser.launch()

    # then
    assert actual is good_browser
    assert factory.playwrights[0].stopped is True


def test_disconnected_browser_is_replaced():
    """Checks that a crashed Chromium is started again instead of failing every later page."""
    # given
    crashed_browser = FakeBrowser(connected=False)
    new_browser = FakeBrowser()
    lazy_browser = browser.LazyBrowser(start_playwright=FakePlaywrightFactory(launches=[crashed_browser, new_browser]))
    lazy_browser.launch()

    # when
    actual = lazy_browser.launch()

    # then
    assert actual is new_browser


def test_connected_browser_is_reused():
    """Checks that one Chromium serves the whole run, because the server has little memory."""
    # given
    factory = FakePlaywrightFactory(launches=[FakeBrowser()])
    lazy_browser = browser.LazyBrowser(start_playwright=factory)

    # when
    first = lazy_browser.launch()
    second = lazy_browser.launch()

    # then
    assert first is second
    assert len(factory.playwrights) == 1


def test_headed_browser_is_started_when_asked():
    """Checks that the assist can open a visible window, while the server default stays headless."""
    # given
    factory = FakePlaywrightFactory(launches=[FakeBrowser(), FakeBrowser()])

    # when
    browser.LazyBrowser(start_playwright=factory, headless=False).launch()
    browser.LazyBrowser(start_playwright=factory).launch()

    # then
    assert [playwright.chromium.headless_values for playwright in factory.playwrights] == [[False], [True]]


def test_launch_arguments_are_passed_to_chromium():
    """Checks that extra launch arguments, such as the window size, reach Chromium."""
    # given
    factory = FakePlaywrightFactory(launches=[FakeBrowser()])

    # when
    browser.LazyBrowser(start_playwright=factory, args=['--window-size=540,1000']).launch()

    # then
    assert [playwright.chromium.args_values for playwright in factory.playwrights] == [[['--window-size=540,1000']]]
