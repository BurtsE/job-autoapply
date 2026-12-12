// Fetches the answers and reports a sent form for the content script, which must not call another origin itself.
const SERVER_BASE = new URL(__SERVER_BASE__ + '/');
const FILL_PATH_SUFFIX = '/fill.json';
const SENT_PATH_SUFFIX = '/sent';

const checkedUrl = (rawUrl) => {
  const url = new URL(rawUrl);
  if (url.origin !== SERVER_BASE.origin || !url.pathname.startsWith(SERVER_BASE.pathname) ||
      !/^[\w-]+\/[\w-]+\/fill\.json$/.test(url.pathname.slice(SERVER_BASE.pathname.length)) ||
      url.search || url.hash || url.username || url.password) {
    throw new Error('the address is not the configured server');
  }
  return url;
};

const handle = async (message, sender) => {
  const tabId = sender.tab?.id;
  const key = 'queue:' + tabId;
  if (message.type === 'start-queue') {
    const dashboard = new URL(sender.url);
    const prefix = SERVER_BASE.pathname + 'queue/';
    if (!tabId || dashboard.origin !== SERVER_BASE.origin || !dashboard.pathname.startsWith(prefix) ||
        !/^\d+\/[a-f0-9]{32}$/.test(dashboard.pathname.slice(prefix.length))) {
      return {ok: false};
    }
    dashboard.hash = 'continue';
    const fill = checkedUrl(message.url.replace(/\/go$/, FILL_PATH_SUFFIX));
    await chrome.storage.session.set({[key]: {dashboard: dashboard.href, fill: fill.href}});
    return {ok: true};
  }
  const url = checkedUrl(message.url);
  if (message.type === 'fetch-fill') {
    const response = await fetch(url.href, {credentials: 'omit', cache: 'no-store', redirect: 'error'});
    return response.ok ? {ok: true, data: await response.json()} : {ok: false, error: 'status ' + response.status};
  }
  if (message.type === 'sent') {
    url.pathname = url.pathname.slice(0, -FILL_PATH_SUFFIX.length) + SENT_PATH_SUFFIX;
    const response = await fetch(url.href, {method: 'POST', credentials: 'omit', cache: 'no-store', redirect: 'error'});
    if (response.ok && tabId) {
      const queue = (await chrome.storage.session.get(key))[key];
      if (queue?.fill === message.url) {
        await chrome.storage.session.remove(key);
        await chrome.tabs.update(tabId, {url: queue.dashboard});
      }
    }
    return {ok: response.ok, error: response.ok ? '' : 'status ' + response.status};
  }
  return {ok: false, error: 'unknown message'};
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  handle(message, sender).then(sendResponse, (error) => sendResponse({ok: false, error: String(error)}));
  return true;
});

chrome.tabs?.onRemoved.addListener((id) => chrome.storage.session.remove('queue:' + id));
