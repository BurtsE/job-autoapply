// Fetches the answers and reports a sent form for the content script, which must not call another origin itself.
const ALLOWED_HOST = __ALLOWED_HOST__;
const FILL_PATH_SUFFIX = '/fill.json';
const SENT_PATH_SUFFIX = '/sent';

const checkedUrl = (rawUrl) => {
  const url = new URL(rawUrl);
  if (url.host !== ALLOWED_HOST || !url.pathname.endsWith(FILL_PATH_SUFFIX)) {
    throw new Error('the address is not the configured server');
  }
  return url;
};

const handle = async (message) => {
  const url = checkedUrl(message.url);
  if (message.type === 'fetch-fill') {
    const response = await fetch(url.href, {credentials: 'omit', cache: 'no-store'});
    return response.ok ? {ok: true, data: await response.json()} : {ok: false, error: 'status ' + response.status};
  }
  if (message.type === 'sent') {
    url.pathname = url.pathname.slice(0, -FILL_PATH_SUFFIX.length) + SENT_PATH_SUFFIX;
    const response = await fetch(url.href, {method: 'POST', credentials: 'omit', cache: 'no-store'});
    return {ok: response.ok, error: response.ok ? '' : 'status ' + response.status};
  }
  return {ok: false, error: 'unknown message'};
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  handle(message).then(sendResponse, (error) => sendResponse({ok: false, error: String(error)}));
  return true;
});
